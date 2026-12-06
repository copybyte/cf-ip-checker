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
# 1. 最大允许延迟阈值（毫秒）
MAX_LATENCY_MS = 500
# 2. 按延迟从低到高排序后，最多截取输出前多少个节点（可随意修改，如 30、50、100）
TOP_LIMIT = 3000
# 3. 原始原料文件名（只读，绝对不改动）
SOURCE_FILENAME = "all_ip.txt"
# 4. 测速筛选后单独生成的新文件名
OUTPUT_FILENAME = "valid_ip.txt"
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

def test_vless_ip(line):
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
        resp = requests.get(TEST_204_URL, proxies=proxies, timeout=2.5)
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

    if 0 < latency <= MAX_LATENCY_MS:
        clean_remark = remark.strip() if remark.strip() else "#优选"
        if not clean_remark.startswith("#"):
            clean_remark = "#" + clean_remark
        formatted_line = f"{ip}:{port}{clean_remark}-{latency}ms"
        print(f"[保留] {formatted_line}")
        return (latency, formatted_line)
    elif latency > MAX_LATENCY_MS:
        print(f"[剔除-过高延迟] {ip}:{port} -> {latency}ms")
    return None

def get_gist_lines():
    res = requests.get(GIST_API_URL, headers=HEADERS, timeout=15)
    res.raise_for_status()
    files = res.json()["files"]
    if SOURCE_FILENAME not in files:
        raise KeyError(f"Gist 中找不到文件 {SOURCE_FILENAME}，当前存在的文件有: {list(files.keys())}")
    return files[SOURCE_FILENAME]["content"].splitlines()

def update_gist_new_file(valid_lines):
    payload = {
        "files": {
            OUTPUT_FILENAME: {
                "content": "\n".join(valid_lines)
            }
        }
    }
    res = requests.patch(GIST_API_URL, headers=HEADERS, json=payload, timeout=15)
    res.raise_for_status()
    print(f"✅ 成功生成/更新 {OUTPUT_FILENAME}（原 {SOURCE_FILENAME} 未改动）！实际写入最优节点数: {len(valid_lines)}")

if __name__ == "__main__":
    raw_lines = get_gist_lines()
    seen = set()
    unique_lines = []
    for l in raw_lines:
        key = l.split("#")[0].strip()
        if key and key not in seen:
            seen.add(key)
            unique_lines.append(l)

    print(f"从 {SOURCE_FILENAME} 读取去重后共 {len(unique_lines)} 个节点，开始 15 线程并发测速（阈值 <= {MAX_LATENCY_MS}ms）...")
    with ThreadPoolExecutor(max_workers=15) as executor:
        results = list(executor.map(test_vless_ip, unique_lines))
    
    valid_results = [r for r in results if r is not None]
    # 按实测延迟从低到高排序
    valid_results.sort(key=lambda x: x[0])
    
    print(f"测速完成！总计符合条件存活节点: {len(valid_results)} 个，将截取前 {TOP_LIMIT} 个写入 {OUTPUT_FILENAME}...")
    
    # 截取前 TOP_LIMIT 个最优节点
    top_results = valid_results[:TOP_LIMIT]
    valid_ips = [item[1] for item in top_results]
    
    if valid_ips:
        update_gist_new_file(valid_ips)
    else:
        print(f"⚠️ 警告：本次无 <= {MAX_LATENCY_MS}ms 的存活 IP，跳过写入 {OUTPUT_FILENAME}。")
