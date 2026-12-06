import os
import re
import json
import time
import socket
import urllib.parse
import subprocess
import requests
from concurrent.futures import ThreadPoolExecutor

# ================= 直接在这里修改开关和数量变量 =================
ENABLE_AL = False     # 阿里优选测速开关：True = 开启测速，False = 关闭（跳过不测）
ENABLE_BWG = True    # 搬瓦工优选测速开关：True = 开启测速，False = 关闭（跳过不测）

AL_LIMIT = 10        # 阿里优选截取前多少个
BWG_LIMIT = 35       # 搬瓦工优选截取前多少个

AL_MAX_MS = 2500     # 阿里优选最大允许延迟 (ms)
BWG_MAX_MS = 500     # 搬瓦工优选最大允许延迟 (ms)
# ===============================================================

GIST_ID = os.environ["GIST_ID"].strip()
GH_TOKEN = os.environ["GH_TOKEN"].strip()
VLESS_URI = os.environ["VLESS_URI"].strip()

# 任务列表：(开关状态, "只读源文件名", "测速输出文件名", "默认备注前缀", 最大延迟上限ms, 截取最优数量)
TASKS = [
    (ENABLE_AL, "al_ip", "al_valid.txt", "#阿里优选", AL_MAX_MS, AL_LIMIT),
    (ENABLE_BWG, "bwg_ip", "bwg_valid.txt", "#瓦工优选", BWG_MAX_MS, BWG_LIMIT)
]

HEADERS = {
    "Authorization": f"token {GH_TOKEN}",
    "Accept": "application/vnd.github.v3+json"
}

GIST_API_URL = "".join(["https://", "api.", "github.", "com/gists/", GIST_ID])
TEST_204_URL = "".join(["http://", "www.", "gstatic.", "com/generate_204"])

def parse_vless_uri(uri):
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
        "sni": raw_sni
    }

VLESS_INFO = parse_vless_uri(VLESS_URI)

def get_free_port():
    with socket.socket(socket.AF_INET, socket.SOCK_STREAM) as s:
        s.bind(("127.0.0.1", 0))
        return s.getsockname()[1]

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
    xray_config = {
        "log": {"loglevel": "error"},
        "inbounds": [{
            "port": local_port,
            "listen": "127.0.0.1",
            "protocol": "socks",
            "settings": {"udp": False}
        }],
        "outbounds": [{
            "protocol": "vless",
            "settings": {
                "vnext": [{
                    "address": ip,
                    "port": port,
                    "users": [{"id": VLESS_INFO["uuid"], "encryption": "none"}]
                }]
            },
            "streamSettings": {
                "network": "ws",
                "security": "tls",
                "tlsSettings": {
                    "serverName": VLESS_INFO["sni"],
                    "fingerprint": "chrome"
                },
                "wsSettings": {
                    "path": VLESS_INFO["path"],
                    "headers": {"Host": VLESS_INFO["host"]}
                }
            }
        }]
    }

    config_path = f"/tmp/xray_{local_port}.json"
    with open(config_path, "w") as f:
        json.dump(xray_config, f)

    proc = subprocess.Popen(
        ["./xray", "run", "-c", config_path],
        stdout=subprocess.PIPE,
        stderr=subprocess.PIPE
    )
    
    latency = -1
    try:
        time.sleep(0.4)
        if proc.poll() is not None:
            return None

        proxies = {
            "http": f"socks5h://127.0.0.1:{local_port}",
            "https": f"socks5h://127.0.0.1:{local_port}"
        }
        start = time.time()
        resp = requests.get(TEST_204_URL, proxies=proxies, timeout=3.0)
        if resp.status_code == 204:
            latency = int((time.time() - start) * 1000)
    except Exception:
        latency = -1
    finally:
        if proc.poll() is None:
            proc.terminate()
            proc.wait()
        if os.path.exists(config_path):
            os.remove(config_path)

    if 0 < latency <= max_latency:
        clean_remark = remark.strip() if remark.strip() else default_remark
        if not clean_remark.startswith("#"):
            clean_remark = "#" + clean_remark
        formatted_line = f"{ip}:{port}{clean_remark}"
        print(f"[保留] {formatted_line} (实测: {latency}ms)")
        return (latency, formatted_line)
    return None

def get_all_gist_files():
    res = requests.get(GIST_API_URL, headers=HEADERS, timeout=15)
    res.raise_for_status()
    return res.json()["files"]

def update_gist_files(files_payload):
    if not files_payload:
        print("ℹ️ 本次没有任何开启的任务产生了有效更新，跳过写入 Gist。")
        return
    payload = {"files": files_payload}
    res = requests.patch(GIST_API_URL, headers=HEADERS, json=payload, timeout=15)
    res.raise_for_status()
    print(f"✅ 成功批量更新 Gist 输出文件: {list(files_payload.keys())}")

if __name__ == "__main__":
    if not any(t[0] for t in TASKS):
        print("⏸️ 所有测速任务均已关闭（ENABLE_AL=False 且 ENABLE_BWG=False），脚本直接结束。")
        exit(0)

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

        print(f"\n--- 开始测速 [{src_name}] -> [{out_name}] (上限 {max_latency}ms，截取前 {top_limit} 个)，去重共 {len(unique_tasks)} 个 ---")
        with ThreadPoolExecutor(max_workers=15) as executor:
            results = list(executor.map(test_vless_ip, unique_tasks))

        valid_results = [r for r in results if r is not None]
        valid_results.sort(key=lambda x: x[0])

        top_results = valid_results[:top_limit]
        # 从 01 开始按排序顺序递增编号，例如：8.210.25.237:20201#阿里优选01
        valid_ips = [f"{item[1]}-{idx:02d}" for idx, item in enumerate(top_results, start=1)]

        print(f"[{src_name}] 测速完成！合格存活: {len(valid_results)} 个，截取前 {len(valid_ips)} 个写入 {out_name}")

        if valid_ips:
            output_payload[out_name] = {"content": "\n".join(valid_ips)}

    update_gist_files(output_payload)
