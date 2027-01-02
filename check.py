import os
import re
import json
import time
import socket
import threading
import urllib.parse
import subprocess
from concurrent.futures import ThreadPoolExecutor
import requests

# ================= 开关和数量（在 YAML 里改） =================
def env_bool(name: str, default: str) -> bool:
    return os.environ.get(name, default).strip().lower() == "true"


ENABLE_DOMESTIC = env_bool("ENABLE_DOMESTIC", "false")
ENABLE_OVERSEAS = env_bool("ENABLE_OVERSEAS", "true")


def parse_quota(text: str) -> dict:
    """'腾讯=10，阿里=5' -> {'腾讯': ('腾讯', 10), ...}，键用小写以忽略大小写"""
    quota = {}
    for item in re.split(r"[,，]", text):
        if not item.strip():
            continue
        m = re.fullmatch(r"\s*(.+?)\s*[=＝]\s*(\d+)\s*", item)
        if not m or int(m.group(2)) < 1:
            print(f"⚠️ 名称数量格式错误，已忽略: {item.strip()}")
            continue
        quota[m.group(1).casefold()] = (m.group(1), int(m.group(2)))
    return quota


# 只保存这里写到的名称
DOMESTIC_QUOTA = parse_quota(os.environ.get("DOMESTIC_NAMES") or "阿里CN=20,阿里HK=20")
OVERSEAS_QUOTA = parse_quota(os.environ.get("OVERSEAS_NAMES") or "搬瓦工=25,DMIT=12")

DOMESTIC_MAX_MS = 3600   # 国内最大允许延迟 (ms)
OVERSEAS_MAX_MS = 1000   # 海外最大允许延迟 (ms)

MAX_WORKERS = 15       # 并发线程数
REQUEST_TIMEOUT = 4.0  # 单次测速超时时间 (秒)
XRAY_BIN = os.environ.get("XRAY_BIN", "./xray")
# ===============================================================

# check.py：从 VALID_GIST_ID 读取，结果写入 LAST_GIST_ID
VALID_GIST_ID = os.environ["VALID_GIST_ID"].strip()
LAST_GIST_ID = os.environ.get("LAST_GIST_ID", "").strip()
GH_TOKEN = os.environ["GH_TOKEN"].strip()
VLESS_URI = os.environ["VLESS_URI"].strip()

# 任务列表：(开关, 读取文件, 输出文件, 最大延迟ms, 名称数量)
TASKS = [
    (ENABLE_DOMESTIC, "valid_domestic_ip.txt", "last_domestic_ip.txt", DOMESTIC_MAX_MS, DOMESTIC_QUOTA),
    (ENABLE_OVERSEAS, "valid_overseas_ip.txt", "last_overseas_ip.txt", OVERSEAS_MAX_MS, OVERSEAS_QUOTA),
]

HEADERS = {
    "Authorization": f"token {GH_TOKEN}",
    "Accept": "application/vnd.github.v3+json",
}

TEST_204_URL = "http://www.gstatic.com/generate_204"


def parse_vless_uri(uri: str) -> dict:
    parsed = urllib.parse.urlparse(uri)
    uuid = parsed.username
    default_host = parsed.hostname
    params = dict(urllib.parse.parse_qsl(parsed.query))
    raw_path = urllib.parse.unquote(params.get("path", "/"))
    raw_host = urllib.parse.unquote(params.get("host", default_host))
    raw_sni = urllib.parse.unquote(params.get("sni", raw_host))
    # 只打印节点类型，不含敏感信息（本脚本只支持 ws + tls）
    print(f"节点类型: network={params.get('type')}, security={params.get('security')}")
    return {
        "uuid": uuid,
        "path": raw_path,
        "host": raw_host,
        "sni": raw_sni,
    }


VLESS_INFO = parse_vless_uri(VLESS_URI)

# ---------- 错误记录（只保留前 8 条） ----------
ERR_LOCK = threading.Lock()
ERR_SAMPLES = []


def record_err(msg: str) -> None:
    for secret in (VLESS_INFO["uuid"], VLESS_INFO["sni"],
                   VLESS_INFO["host"], VLESS_INFO["path"]):
        if secret and len(secret) > 1:
            msg = msg.replace(secret, "***")
    with ERR_LOCK:
        if len(ERR_SAMPLES) < 8:
            ERR_SAMPLES.append(msg)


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


def test_vless_ip(args):
    line, max_latency = args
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
    log_path = config_path + ".log"
    xray_config = {
        "log": {"loglevel": "info"},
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
                    "address": ip,
                    "port": port,
                    "id": VLESS_INFO["uuid"],
                    "encryption": "none",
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
                        "host": VLESS_INFO["host"],
                    },
                },
            }
        ],
    }

    with open(config_path, "w", encoding="utf-8") as f:
        json.dump(xray_config, f)

    proc = None
    latency = -1
    reason = "未知"
    try:
        with open(log_path, "w") as log:
            proc = subprocess.Popen(
                [XRAY_BIN, "run", "-c", config_path],
                stdout=log,
                stderr=subprocess.STDOUT,
            )
        time.sleep(0.4)
        if proc.poll() is not None:
            reason = f"Xray 启动即退出，代码 {proc.returncode}"
        else:
            proxies = {
                "http": f"socks5h://127.0.0.1:{local_port}",
                "https": f"socks5h://127.0.0.1:{local_port}",
            }
            with requests.Session() as session:
                start = time.perf_counter()
                resp = session.get(TEST_204_URL, proxies=proxies, timeout=REQUEST_TIMEOUT)
                reason = f"HTTP {resp.status_code}"
                if resp.status_code == 204:
                    latency = int((time.perf_counter() - start) * 1000)
    except Exception as e:
        reason = f"{type(e).__name__}: {e}"
    finally:
        stop_process(proc)
        if latency < 0:
            tail = ""
            if os.path.exists(log_path):
                with open(log_path, errors="replace") as f:
                    tail = f.read()[-800:]
            record_err(f"{ip}:{port} | {reason}\n{tail}")
        for p in (config_path, log_path):
            try:
                os.remove(p)
            except OSError:
                pass

    if 0 < latency <= max_latency:
        clean_tag = remark.strip().lstrip("#").strip()
        return (latency, ip, port, clean_tag)
    return None


def get_all_gist_files(gist_id: str) -> dict:
    res = requests.get(f"https://api.github.com/gists/{gist_id}", headers=HEADERS, timeout=15)
    res.raise_for_status()
    return res.json()["files"]


def get_content(info: dict) -> str:
    # 超过约 1MB 的文件会被 API 截断，需要从 raw_url 读取
    if not info.get("truncated"):
        return info["content"]
    res = requests.get(info["raw_url"], timeout=30)
    res.raise_for_status()
    res.encoding = "utf-8"
    return res.text


def update_gist_files(gist_id: str, files_payload: dict) -> None:
    if not files_payload:
        print("ℹ️ 本次没有任何开启的任务产生可保存 IP，跳过写入 Gist，旧文件保持不变。")
        return
    res = requests.patch(
        f"https://api.github.com/gists/{gist_id}",
        headers=HEADERS, json={"files": files_payload}, timeout=30,
    )
    res.raise_for_status()
    print(f"✅ 成功批量更新 Gist 输出文件: {list(files_payload.keys())}")


if __name__ == "__main__":
    if not any(t[0] for t in TASKS):
        print("⏸️ 所有测速任务均已关闭（ENABLE_DOMESTIC 和 ENABLE_OVERSEAS 均为 False），脚本直接结束。")
        raise SystemExit(0)

    subprocess.run([XRAY_BIN, "version"], check=False)

    if not LAST_GIST_ID:
        raise SystemExit("缺少 LAST_GIST_ID")

    gist_files = get_all_gist_files(VALID_GIST_ID)
    output_payload = {}

    for is_enabled, src_name, out_name, max_latency, quota in TASKS:
        if not is_enabled:
            print(f"\n⏸️ 跳过测速：[{src_name}] 开关已设为关闭 (False)")
            continue

        if src_name not in gist_files:
            print(f"\n⚠️ 跳过：Gist 中未找到源文件 {src_name}")
            continue

        raw_lines = get_content(gist_files[src_name]).splitlines()
        seen = set()
        unique_tasks = []
        for l in raw_lines:
            key = l.split("#")[0].strip()
            if key and key not in seen:
                seen.add(key)
                unique_tasks.append((l, max_latency))

        print(
            f"\n--- 开始测速 [{src_name}] -> [{out_name}] "
            f"(上限 {max_latency}ms，保存: {', '.join(f'{n}={c}' for n, c in quota.values()) or '无'})，去重共 {len(unique_tasks)} 个 ---"
        )
        ERR_SAMPLES.clear()
        with ThreadPoolExecutor(max_workers=MAX_WORKERS) as executor:
            results = list(executor.map(test_vless_ip, unique_tasks))

        # 1. 收集所有测速合格 IP
        all_qualified = [r for r in results if r is not None]

        # 一个都没通时打印失败样本
        if not all_qualified:
            for msg in ERR_SAMPLES:
                print("❌", msg)

        # 2. 按延迟从小到大排序，并在控制台打印排序后的所有结果
        sorted_qualified = sorted(all_qualified, key=lambda x: x[0])
        print(f"\n📊 [{src_name}] 所有结果按名称分组、按延迟排序（共 {len(sorted_qualified)} 个）：")
        # 日志按名称分组打印，组内按延迟从小到大
        by_name = {}
        for lat, ip, port, tag in sorted_qualified:
            by_name.setdefault(tag, []).append((lat, ip, port))
        for tag, items in sorted(by_name.items()):
            print(f"\n【{tag or '无备注'}】共 {len(items)} 个")
            for rank, (lat, ip, port) in enumerate(items, start=1):
                print(f"  #{rank}: {ip}:{port} (实测: {lat}ms)")

        # 3. 只保存 quota 里写到的名称，各取延迟最低的 N 个
        groups = {}
        found = set()
        for _, ip, port, tag in sorted_qualified:
            key = tag.casefold()
            if key not in quota:
                continue
            found.add(key)
            members = groups.setdefault(tag, [])
            if len(members) < quota[key][1]:
                members.append((ip, port))

        for key, (name, _) in quota.items():
            if key not in found:
                print(f"⚠️ 名称【{name}】本次没有合格 IP（全部没通，或与备注不一致）")

        valid_ips = [
            f"{ip}:{port}#{tag}{idx:02d}｜{ip}"
            for tag, members in sorted(groups.items(), key=lambda g: list(quota).index(g[0].casefold()))
            for idx, (ip, port) in enumerate(members, start=1)
        ]

        print(
            f"[{src_name}] 测速完成！合格存活: {len(all_qualified)} 个，"
            f"最终保存 {len(valid_ips)} 个"
        )

        if valid_ips:
            output_payload[out_name] = {"content": "\n".join(valid_ips)}
        else:
            print(f"⚠️ [{src_name}] 本次无可保存 IP，保留 Gist 中原有的 [{out_name}] 不做修改。")

    update_gist_files(LAST_GIST_ID, output_payload)
