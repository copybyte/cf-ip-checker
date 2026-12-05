import os
import re
import ssl
import socket
import requests
from concurrent.futures import ThreadPoolExecutor

GIST_ID = os.environ["GIST_ID"]
GH_TOKEN = os.environ["GH_TOKEN"]
CF_DOMAIN = os.environ["CF_DOMAIN"]

HEADERS = {
    "Authorization": f"token {GH_TOKEN}",
    "Accept": "application/vnd.github.v3+json"
}

def get_gist_lines():
    url = f"https://github.com{GIST_ID}"
    res = requests.get(url, headers=HEADERS, timeout=15)
    res.raise_for_status()
    content = res.json()["files"]["ip.txt"]["content"]
    return content.splitlines()

def check_proxy_ip(line):
    line = line.strip()
    if not line or line.startswith("#"):
        return None
    
    # 提取 IP, 端口, 备注
    match = re.match(r"^([^:#\s]+):(\d+)(.*)$", line)
    if not match:
        return None
    
    ip, port_str, remark = match.groups()
    port = int(port_str)
    
    # 自动过滤掉不支持 TLS 的 80 端口
    if port == 80:
        return None

    # 发起真实 TLS + HTTP 探测，验证能否正常反代你的 CF 域名
    try:
        context = ssl.create_default_context()
        context.check_hostname = False
        context.verify_mode = ssl.CERT_NONE
        
        with socket.create_connection((ip, port), timeout=3) as sock:
            with context.wrap_socket(sock, server_hostname=CF_DOMAIN) as ssock:
                req = (
                    f"GET / HTTP/1.1\r\n"
                    f"Host: {CF_DOMAIN}\r\n"
                    f"User-Agent: Mozilla/5.0\r\n"
                    f"Connection: close\r\n\r\n"
                ).encode()
                ssock.sendall(req)
                resp = ssock.recv(512).decode("utf-8", errors="ignore")
                # 只要收到 Cloudflare 返回的有效 HTTP 状态码即判定存活
                if any(code in resp for code in ["HTTP/1.1 200", "HTTP/1.1 400", "HTTP/1.1 404", "HTTP/1.1 101", "HTTP/1.1 301", "HTTP/1.1 302"]):
                    return f"{ip}:{port}{remark}"
    except Exception:
        pass
    return None

def update_gist(valid_lines):
    url = f"https://github.com{GIST_ID}"
    payload = {
        "files": {
            "ip.txt": {
                "content": "\n".join(valid_lines)
            }
        }
    }
    res = requests.patch(url, headers=HEADERS, json=payload, timeout=15)
    res.raise_for_status()
    print(f"成功更新 Gist！当前存活 IP 数量: {len(valid_lines)}")

if __name__ == "__main__":
    raw_lines = get_gist_lines()
    # 去重（按 IP:端口 去重）
    seen = set()
    unique_lines = []
    for l in raw_lines:
        key = l.split("#")[0].strip()
        if key and key not in seen:
            seen.add(key)
            unique_lines.append(l)

    print(f"去重后待检测总数: {len(unique_lines)}")
    
    with ThreadPoolExecutor(max_workers=50) as executor:
        results = list(executor.map(check_proxy_ip, unique_lines))
    
    valid_ips = [r for r in results if r is not None]
    
    # 防止网络异常导致误清空整个列表，只有存活数大于 0 才更新
    if valid_ips:
        update_gist(valid_ips)
    else:
        print("警告：本次检测无存活 IP，跳过更新以防清空列表。")
