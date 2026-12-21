import os
import re
import json
import time
import socket
import urllib.parse
import subprocess
from concurrent.futures import ThreadPoolExecutor
import requests

# ================= 直接在这里修改开关和数量变量 =================
ENABLE_AL = False       # 阿里优选测速开关：True = 开启测速，False = 关闭（跳过不测）
ENABLE_BWG = True      # 搬瓦工优选测速开关：True = 开启测速，False = 关闭（跳过不测）

AL_LIMIT = 10          # 阿里优选保存数量
BWG_LIMIT = 36         # 搬瓦工优选保存数量

AL_MAX_MS = 2500       # 阿里优选最大允许延迟 (ms)
BWG_MAX_MS = 500       # 搬瓦工优选最大允许延迟 (ms)

MAX_WORKERS = 15       # 并发线程数
REQUEST_TIMEOUT = 3.0  # 单次测速超时时间 (秒)
XRAY_BIN = os.environ.get("XRAY_BIN", "./xray")
# ===============================================================

GIST_ID = os.environ["GIST_ID"].strip()
GH_TOKEN = os.environ["GH_TOKEN"].strip()
VLESS_URI = os.environ["VLESS_URI"].strip()

# 任务列表：(开关状态, "只读源文件名", "测速输出文件名", "默认备注前缀", 最大延迟上限ms, 保存数量上限)
TASKS = [
    (ENABLE_AL, "al_ip", "al_valid.txt", "阿里HK", AL_MAX_MS, AL_LIMIT),
    (ENABLE_BWG, "bwg_ip", "bwg_valid.txt", "瓦工LA", BWG_MAX_MS, BWG_LIMIT),
]

HEADERS = {
    "Authorization": f"token {GH_TOKEN}",
    "Accept": "application/vnd.github.v3+json",
}

GIST_API_URL = f"https://api.github.com/gists/{GIST_ID}"
TEST_204_URL = "http://www.gstatic.com/generate_204"


def parse_vless_uri(uri: str) -> dict:
    parsed = urllib.parse.urlparse(uri)
    uuid = parsed.username
    default_host = parsed.hostname
    params = dict(urllib.parse.parse_qsl(parsed.query))
    raw_path = urllib.parse.unquote(params.get("path", "/"))
    raw_host = urllib.parse.unquote(params.get("host", default_host))
    raw_sni = urllib.parse.unquote(params.get("sni", raw_host))
    return {
        "uuid": uuid,
        "path": raw_path,
        "host": raw_host,
        "sni": raw_sni,
    }


VLESS_INFO = parse_vless_uri(VLESS_URI)


def get_free_port() -> int:
    with socket.socket(socket.AF_INET, socket.SOCK_STREAM) as s:
        s.bind(("127.0.0.1", 0))
        return s.getsockname()[1]


def stop_process(proc: subprocess.Popen | None) -> None:
    if proc is None or proc.poll() is not None:
        return
    proc.terminate()
    try:
        proc.wait(timeout=1.5)
    except subprocess.TimeoutExpired:
        proc.kill()
        proc.wait()


def normalize_remark(raw_remark: str, default_remark: str) -> str:
    chosen = raw_remark.strip() if raw_remark.strip() else default_remark.strip()
    chosen = chosen.lstrip("#").strip()
    return chosen or "节点"


def test_vless_ip(args):
    line, default_remark, max_latency = args
    line = line.strip()
    if not line or line.startswith("#"):
        return None

    match = re.match(r"^([^:#\s]+):(\d+)(.*)$", line)
    if not match:
        return None

    ip, port_str, remark = match.groups()
    port = int(port_str)

    local_port = get_free_port()
    config_path = f"/tmp/xray_{local_port}_{os.getpid()}.json"
    xray_config = {
        "log": {"loglevel": "error"},
        "inbounds": [
            {
                "port": local_port,
                "listen": "127.0.0.1",
                "protocol": "socks",
                "settings": {"udp": False},
            }
        ],
        "outbounds": [
            {
                "protocol": "vless",
                "settings": {
                    "vnext": [
                        {
                            "address": ip,
                            "port": port,
                            "users": [{"id": VLESS_INFO["uuid"], "encryption": "none"}],
                        }
                    ]
                },
                "streamSettings": {
                    "network": "ws",
                    "security": "tls",
                    "tlsSettings": {
                        "serverName": VLESS_INFO["sni"],
                        "fingerprint": "chrome",
                    },
                    "wsSettings": {
                        "path": VLESS_INFO["path"],
                        "headers": {"Host": VLESS_INFO["host"]},
                    },
                },
            }
        ],
    }

    with open(config_path, "w", encoding="utf-8") as f:
        json.dump(xray_config, f)

    proc = None
    latency = -1
    try:
        proc = subprocess.Popen(
            [XRAY_BIN, "run", "-c", config_path],
            stdout=subprocess.DEVNULL,
            stderr=subprocess.DEVNULL,
        )
        time.sleep(0.4)
        if proc.poll() is not None:
            return None

        proxies = {
            "http": f"socks5h://127.0.0.1:{local_port}",
            "https": f"socks5h://127.0.0.1:{local_port}",
        }
        with requests.Session() as session:
            start = time.perf_counter()
            resp = session.get(TEST_204_URL, proxies=proxies, timeout=REQUEST_TIMEOUT)
            if resp.status_code == 204:
                latency = int((time.perf_counter() - start) * 1000)
    except Exception:
        latency = -1
    finally:
        stop_process(proc)
        if os.path.exists(config_path):
            try:
                os.remove(config_path)
            except OSError:
                pass

    if 0 < latency <= max_latency:
        clean_tag = normalize_remark(remark, default_remark)
        return (latency, ip, port, clean_tag)
    return None


def get_all_gist_files() -> dict:
    res = requests.get(GIST_API_URL, headers=HEADERS, timeout=15)
    res.raise_for_status()
    return res.json()["files"]


def update_gist_files(files_payload: dict) -> None:
    if not files_payload:
        print("ℹ️ 本次没有任何开启的任务产生可保存 IP，跳过写入 Gist，旧文件保持不变。")
        return
    payload = {"files": files_payload}
    res = requests.patch(GIST_API_URL, headers=HEADERS, json=payload, timeout=15)
    res.raise_for_status()
    print(f"✅ 成功批量更新 Gist 输出文件: {list(files_payload.keys())}")


if __name__ == "__main__":
    if not any(t[0] for t in TASKS):
        print("⏸️ 所有测速任务均已关闭（ENABLE_AL=False 且 ENABLE_BWG=False），脚本直接结束。")
        raise SystemExit(0)

    gist_files = get_all_gist_files()
    output_payload = {}

    for is_enabled, src_name, out_name, default_remark, max_latency, top_limit in TASKS:
        if not is_enabled:
            print(f"\n⏸️ 跳过测速：[{src_name}] 开关已设为关闭 (False)")
            continue

        if src_name not in gist_files:
            print(f"\n⚠️ 跳过：Gist 中未找到源文件 {src_name}")
            continue

        raw_lines = gist_files[src_name]["content"].splitlines()
        seen = set()
        unique_tasks = []
        for l in raw_lines:
            key = l.split("#")[0].strip()
            if key and key not in seen:
                seen.add(key)
                unique_tasks.append((l, default_remark, max_latency))

        effective_limit = max(0, top_limit)
        print(
            f"\n--- 开始测速 [{src_name}] -> [{out_name}] "
            f"(上限 {max_latency}ms，排序后取前 {effective_limit} 个)，去重共 {len(unique_tasks)} 个 ---"
        )
        with ThreadPoolExecutor(max_workers=MAX_WORKERS) as executor:
            results = list(executor.map(test_vless_ip, unique_tasks))

        # 1. 收集所有测速合格 IP
        all_qualified = [r for r in results if r is not None]

        # 2. 按延迟从小到大排序，并在控制台打印排序后的所有结果
        sorted_qualified = sorted(all_qualified, key=lambda x: x[0])
        print(f"\n📊 [{src_name}] 所有结果按延迟从小到大排序（共 {len(sorted_qualified)} 个）：")
        for rank, (lat, ip, port, _) in enumerate(sorted_qualified, start=1):
            print(f"  #{rank}: {ip}:{port} (实测: {lat}ms)")

        # 3. 直接取前 effective_limit 个保存
        save_candidates = sorted_qualified[:effective_limit]

        # 4. 保存文本样式：IP:端口#瓦工LA02~216.24.189.100
        valid_ips = [
            f"{ip}:{port}#{tag}{idx:02d}~{ip}"
            for idx, (_, ip, port, tag) in enumerate(save_candidates, start=1)
        ]

        print(
            f"[{src_name}] 测速完成！合格存活: {len(all_qualified)} 个，"
            f"最终保存 {len(valid_ips)} 个"
        )

        if valid_ips:
            output_payload[out_name] = {"content": "\n".join(valid_ips)}
        else:
            print(f"⚠️ [{src_name}] 本次无可保存 IP，保留 Gist 中原有的 [{out_name}] 不做修改。")

    update_gist_files(output_payload)
import os
import re
import json
import time
import socket
import urllib.parse
import subprocess
from concurrent.futures import ThreadPoolExecutor
import requests

# ================= 直接在这里修改开关和数量变量 =================
ENABLE_AL = True       # 阿里优选测速开关：True = 开启测速，False = 关闭（跳过不测）
ENABLE_BWG = True      # 搬瓦工优选测速开关：True = 开启测速，False = 关闭（跳过不测）

AL_LIMIT = 10          # 阿里优选保存数量
BWG_LIMIT = 36         # 搬瓦工优选保存数量

AL_MAX_MS = 2500       # 阿里优选最大允许延迟 (ms)
BWG_MAX_MS = 500       # 搬瓦工优选最大允许延迟 (ms)

MAX_WORKERS = 15       # 并发线程数
REQUEST_TIMEOUT = 3.0  # 单次测速超时时间 (秒)
XRAY_BIN = os.environ.get("XRAY_BIN", "./xray")
# ===============================================================

GIST_ID = os.environ["GIST_ID"].strip()
GH_TOKEN = os.environ["GH_TOKEN"].strip()
VLESS_URI = os.environ["VLESS_URI"].strip()

# 任务列表：(开关状态, "只读源文件名", "测速输出文件名", "默认备注前缀", 最大延迟上限ms, 保存数量上限)
TASKS = [
    (ENABLE_AL, "al_ip", "al_valid.txt", "阿里HK", AL_MAX_MS, AL_LIMIT),
    (ENABLE_BWG, "bwg_ip", "bwg_valid.txt", "瓦工LA", BWG_MAX_MS, BWG_LIMIT),
]

HEADERS = {
    "Authorization": f"token {GH_TOKEN}",
    "Accept": "application/vnd.github.v3+json",
}

GIST_API_URL = f"https://api.github.com/gists/{GIST_ID}"
TEST_204_URL = "http://www.gstatic.com/generate_204"


def parse_vless_uri(uri: str) -> dict:
    parsed = urllib.parse.urlparse(uri)
    uuid = parsed.username
    default_host = parsed.hostname
    params = dict(urllib.parse.parse_qsl(parsed.query))
    raw_path = urllib.parse.unquote(params.get("path", "/"))
    raw_host = urllib.parse.unquote(params.get("host", default_host))
    raw_sni = urllib.parse.unquote(params.get("sni", raw_host))
    return {
        "uuid": uuid,
        "path": raw_path,
        "host": raw_host,
        "sni": raw_sni,
    }


VLESS_INFO = parse_vless_uri(VLESS_URI)


def get_free_port() -> int:
    with socket.socket(socket.AF_INET, socket.SOCK_STREAM) as s:
        s.bind(("127.0.0.1", 0))
        return s.getsockname()[1]


def stop_process(proc: subprocess.Popen | None) -> None:
    if proc is None or proc.poll() is not None:
        return
    proc.terminate()
    try:
        proc.wait(timeout=1.5)
    except subprocess.TimeoutExpired:
        proc.kill()
        proc.wait()


def normalize_remark(raw_remark: str, default_remark: str) -> str:
    chosen = raw_remark.strip() if raw_remark.strip() else default_remark.strip()
    chosen = chosen.lstrip("#").strip()
    return chosen or "节点"


def test_vless_ip(args):
    line, default_remark, max_latency = args
    line = line.strip()
    if not line or line.startswith("#"):
        return None

    match = re.match(r"^([^:#\s]+):(\d+)(.*)$", line)
    if not match:
        return None

    ip, port_str, remark = match.groups()
    port = int(port_str)

    local_port = get_free_port()
    config_path = f"/tmp/xray_{local_port}_{os.getpid()}.json"
    xray_config = {
        "log": {"loglevel": "error"},
        "inbounds": [
            {
                "port": local_port,
                "listen": "127.0.0.1",
                "protocol": "socks",
                "settings": {"udp": False},
            }
        ],
        "outbounds": [
            {
                "protocol": "vless",
                "settings": {
                    "vnext": [
                        {
                            "address": ip,
                            "port": port,
                            "users": [{"id": VLESS_INFO["uuid"], "encryption": "none"}],
                        }
                    ]
                },
                "streamSettings": {
                    "network": "ws",
                    "security": "tls",
                    "tlsSettings": {
                        "serverName": VLESS_INFO["sni"],
                        "fingerprint": "chrome",
                    },
                    "wsSettings": {
                        "path": VLESS_INFO["path"],
                        "headers": {"Host": VLESS_INFO["host"]},
                    },
                },
            }
        ],
    }

    with open(config_path, "w", encoding="utf-8") as f:
        json.dump(xray_config, f)

    proc = None
    latency = -1
    try:
        proc = subprocess.Popen(
            [XRAY_BIN, "run", "-c", config_path],
            stdout=subprocess.DEVNULL,
            stderr=subprocess.DEVNULL,
        )
        time.sleep(0.4)
        if proc.poll() is not None:
            return None

        proxies = {
            "http": f"socks5h://127.0.0.1:{local_port}",
            "https": f"socks5h://127.0.0.1:{local_port}",
        }
        with requests.Session() as session:
            start = time.perf_counter()
            resp = session.get(TEST_204_URL, proxies=proxies, timeout=REQUEST_TIMEOUT)
            if resp.status_code == 204:
                latency = int((time.perf_counter() - start) * 1000)
    except Exception:
        latency = -1
    finally:
        stop_process(proc)
        if os.path.exists(config_path):
            try:
                os.remove(config_path)
            except OSError:
                pass

    if 0 < latency <= max_latency:
        clean_tag = normalize_remark(remark, default_remark)
        return (latency, ip, port, clean_tag)
    return None


def get_all_gist_files() -> dict:
    res = requests.get(GIST_API_URL, headers=HEADERS, timeout=15)
    res.raise_for_status()
    return res.json()["files"]


def update_gist_files(files_payload: dict) -> None:
    if not files_payload:
        print("ℹ️ 本次没有任何开启的任务产生可保存 IP，跳过写入 Gist，旧文件保持不变。")
        return
    payload = {"files": files_payload}
    res = requests.patch(GIST_API_URL, headers=HEADERS, json=payload, timeout=15)
    res.raise_for_status()
    print(f"✅ 成功批量更新 Gist 输出文件: {list(files_payload.keys())}")


if __name__ == "__main__":
    if not any(t[0] for t in TASKS):
        print("⏸️ 所有测速任务均已关闭（ENABLE_AL=False 且 ENABLE_BWG=False），脚本直接结束。")
        raise SystemExit(0)

    gist_files = get_all_gist_files()
    output_payload = {}

    for is_enabled, src_name, out_name, default_remark, max_latency, top_limit in TASKS:
        if not is_enabled:
            print(f"\n⏸️ 跳过测速：[{src_name}] 开关已设为关闭 (False)")
            continue

        if src_name not in gist_files:
            print(f"\n⚠️ 跳过：Gist 中未找到源文件 {src_name}")
            continue

        raw_lines = gist_files[src_name]["content"].splitlines()
        seen = set()
        unique_tasks = []
        for l in raw_lines:
            key = l.split("#")[0].strip()
            if key and key not in seen:
                seen.add(key)
                unique_tasks.append((l, default_remark, max_latency))

        effective_limit = max(0, top_limit)
        print(
            f"\n--- 开始测速 [{src_name}] -> [{out_name}] "
            f"(上限 {max_latency}ms，排序后取前 {effective_limit} 个)，去重共 {len(unique_tasks)} 个 ---"
        )
        with ThreadPoolExecutor(max_workers=MAX_WORKERS) as executor:
            results = list(executor.map(test_vless_ip, unique_tasks))

        # 1. 收集所有测速合格 IP
        all_qualified = [r for r in results if r is not None]

        # 2. 按延迟从小到大排序，并在控制台打印排序后的所有结果
        sorted_qualified = sorted(all_qualified, key=lambda x: x[0])
        print(f"\n📊 [{src_name}] 所有结果按延迟从小到大排序（共 {len(sorted_qualified)} 个）：")
        for rank, (lat, ip, port, _) in enumerate(sorted_qualified, start=1):
            print(f"  #{rank}: {ip}:{port} (实测: {lat}ms)")

        # 3. 直接取前 effective_limit 个保存
        save_candidates = sorted_qualified[:effective_limit]

        # 4. 保存文本样式：IP:端口#瓦工LA02~216.24.189.100
        valid_ips = [
            f"{ip}:{port}#{tag}{idx:02d}｜{ip}"
            for idx, (_, ip, port, tag) in enumerate(save_candidates, start=1)
        ]

        print(
            f"[{src_name}] 测速完成！合格存活: {len(all_qualified)} 个，"
            f"最终保存 {len(valid_ips)} 个"
        )

        if valid_ips:
            output_payload[out_name] = {"content": "\n".join(valid_ips)}
        else:
            print(f"⚠️ [{src_name}] 本次无可保存 IP，保留 Gist 中原有的 [{out_name}] 不做修改。")

    update_gist_files(output_payload)
