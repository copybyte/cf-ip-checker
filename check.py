import os
import re
import json
import time
import socket
import urllib.parse
import subprocess
import requests
from concurrent.futures import ThreadPoolExecutor

GIST_ID = os.environ["GIST_ID"].strip()
GH_TOKEN = os.environ["GH_TOKEN"].strip()
VLESS_URI = os.environ["VLESS_URI"].strip()

# ================= 自定义参数区 =================
# 每个分类各自最多截取前多少个最优节点
TOP_LIMIT = 100

# 任务列表格式：("源文件名", "输出文件名", "默认备注前缀", 该地区在GitHub美国服务器测速的允许最大延迟ms)
# 阿里香港从美国GitHub测跨两次太平洋，建议放宽到 1500ms 只要存活即保留；搬瓦工在美国本土，严格限制 500ms
TASKS = [
    ("al_ip", "al_valid.txt", "#阿里优选", 1500),
    ("bwg_ip", "bwg_valid.txt", "#瓦工优选", 500)
]
# ===============================================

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
print(f"节点参数 -> Host: {VLESS_INFO['host']} | SNI: {VLESS_INFO['sni']} | Path: {VLESS_INFO['path']}")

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
            err_msg = proc.stderr.read().decode("utf-8", errors="ignore").strip()
            print(f"[核心报错] {err_msg}")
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
        formatted_line = f"{ip}:{port}{clean_remark}-{latency}ms"
        print(f"[保留] {formatted_line}")
        return (latency, formatted_line)
    elif latency > max_latency:
        print(f"[剔除-超出阈值{max_latency}ms] {ip}:{port} -> {latency}ms")
    return None

def get_all_gist_files():
    res = requests.get(GIST_API_URL, headers=HEADERS, timeout=15)
    res.raise_for_status()
    return res.json()["files"]

def update_gist_files(files_payload):
    if not files_payload:
        return
    payload = {"files": files_payload}
    res = requests.patch(GIST_API_URL, headers=HEADERS, json=payload, timeout=15)
    res.raise_for_status()
    print(f"✅ 成功批量更新 Gist 输出文件: {list(files_payload.keys())}")

if __name__ == "__main__":
    gist_files = get_all_gist_files()
    output_payload = {}

    for src_name, out_name, default_remark, max_latency in TASKS:
        if src_name not in gist_files:
            print(f"⚠️ 跳过：Gist 中未找到源文件 {src_name}")
            continue

        raw_lines = gist_files[src_name]["content"].splitlines()
        seen = set()
        unique_tasks = []
        for l in raw_lines:
            key = l.split("#")[0].strip()
            if key and key not in seen:
                seen.add(key)
                unique_tasks.append((l, default_remark, max_latency))

        print(f"\n--- 开始测速 [{src_name}] -> [{out_name}] (上限 {max_latency}ms)，去重共 {len(unique_tasks)} 个 ---")
        with ThreadPoolExecutor(max_workers=15) as executor:
            results = list(executor.map(test_vless_ip, unique_tasks))

        valid_results = [r for r in results if r is not None]
        valid_results.sort(key=lambda x: x[0])

        top_results = valid_results[:TOP_LIMIT]
        valid_ips = [item[1] for item in top_results]

        print(f"[{src_name}] 测速完成！合格存活: {len(valid_results)} 个，截取前 {len(valid_ips)} 个写入 {out_name}")

        if valid_ips:
            output_payload[out_name] = {"content": "\n".join(valid_ips)}
        else:
            print(f"⚠️ 警告：[{src_name}] 本次无 <= {max_latency}ms 的存活 IP，跳过更新 {out_name}。")

    update_gist_files(output_payload)
