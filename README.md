# VLESS 反代优选 IP 全自动巡检与分发系统 (`CF-ProxyIP-AutoPipeline`)

> 基于 **FOFA 精准挖掘 + GitHub Gist 双源托管 + GitHub Actions 云端 Xray 真连接测速** 的全自动节点保活流水线。实现零本地干预、自动剔除失效（`-1`）及高延迟节点、按真连接延迟排序并定时分发至 EDtunnel / Clash。

---

## 📑 目录

- [一、 系统架构与核心特性](#一-系统架构与核心特性)
- [二、 FOFA 精准搜素与数据清洗](#二-fofa-精准搜素与数据清洗)
- [三、 GitHub Gist 双源仓库配置](#三-github-gist-双源仓库配置)
- [四、 GitHub Actions 自动化部署](#四-github-actions-自动化部署)
- [五、 EDtunnel 与 Clash 客户端接入](#五-edtunnel-与-clash-客户端接入)

---

## 一、 系统架构与核心特性

1. **读写分离保护**：原始原料文件（`al_ip`、`bwg_ip`）只读不改，测速结果独立输出至 `al_valid.txt` 与 `bwg_valid.txt`。
2. **真实协议级测速**：云端拉起官方 `Xray-core` 核心，基于真实 `VLESS + WS + TLS` 链路请求 `https://gstatic.com` 计算端到端真延迟。
3. **分地区智能阈值**：适配 GitHub 美国服务器的物理路由特性，分别为阿里香港（跨洋双跳，阈值 `1500ms`）与搬瓦工洛杉矶（本土互连，阈值 `500ms`）设定独立淘汰线。
4. **自动排序与精简**：自动剔除 `-1` 超时节点，将实测毫秒数写入节点备注（如 `#阿里优选-180ms`），按延迟从低到高排序并截取前 `100` 个最优 IP。
5. **定时巡检与空间清理**：每 12 小时自动运行一次，结束时自动清理临时二进制文件与缓存。

---

## 二、 FOFA 精准搜素与数据清洗

### 1. FOFA 搜索语法（已排除 80 与 8080 端口）

* **阿里云中国香港反代 Cloudflare（超低延迟）**
  ```text
  asn="45102" && country="HK" && server=="cloudflare" && port!="80" && port!="8080"
  ```

* **搬瓦工美国洛杉矶反代 Cloudflare（CN2 GIA 大带宽专线）**
  ```text
  asn="25820" && country="US" && city="Los Angeles" && server=="cloudflare" && port!="80" && port!="8080"
  ```

### 2. Excel / WPS 批量格式化与去重

将 FOFA 导出或复制的 IP（A 列）与端口（B 列）粘贴进表格，在 C1 输入公式并向下填充，随后使用 **「数据 -> 删除重复值」** 去重：

* **阿里云香港原料格式**：
  ```excel
  =A1&":"&B1&"#阿里HK"
  ```
* **搬瓦工洛杉矶原料格式**：
  ```excel
  =A1&":"&B1&"#瓦工LA"
  ```

---

## 三、 GitHub Gist 双源仓库配置

### 1. 申请 Personal Access Token
1. 进入 GitHub **Settings -> Developer settings -> Personal access tokens -> Tokens (classic)**。
2. 点击 **Generate new token (classic)**，仅勾选 **`gist`** 权限，建议有效期设为 `No expiration`。
3. 生成后复制保存 `ghp_` 开头的密钥。

### 2. 创建 Gist 原料库
1. 访问 `https://github.com`，新建一个私密 Gist（**Create secret gist**）。
2. 在同一个 Gist 下创建以下两个**无后缀只读原料文件**，分别粘贴清洗好的 IP 列表：
   * `al_ip`（存放阿里云香港反代 IP）
   * `bwg_ip`（存放搬瓦工洛杉矶反代 IP）
3. 记录浏览器地址栏末尾的 32 位 **Gist ID**（例如 `d8ecb83b08be1ec17aaf3e93be07e4d4`）。

---

## 四、 GitHub Actions 自动化部署

### 1. 配置仓库 Secrets
新建一个 **Private（私密）** 仓库，进入 **Settings -> Secrets and variables -> Actions**，添加以下 **3 个 Repository secrets**：

| 变量名 (Name) | 说明 | 示例值 |
| :--- | :--- | :--- |
| `GH_TOKEN` | 拥有 `gist` 权限的 GitHub Token | `ghp_xxxxxxxxxxxxxxxxxxxx` |
| `GIST_ID` | 你的 Gist 32 位唯一标识符 | `d8ecb83b08be1ec17aaf3e93be07e4d4` |
| `VLESS_URI` | 从 3x-ui 面板导出的原始 `vless://` 链接 | `vless://uuid@domain:443?encryption=none...` |

### 2. 核心测速脚本 `check.py`
在仓库根目录创建 `check.py`：

```python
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
# 每个分类按延迟从低到高排序后，最多截取前多少个最优节点
TOP_LIMIT = 100

# 任务列表：("只读源文件名", "测速输出文件名", "默认备注前缀", GitHub美国服务器测速允许最大延迟ms)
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
        formatted_line = f"{ip}:{port}{clean_remark}-{latency}ms"
        print(f"[保留] {formatted_line}")
        return (latency, formatted_line)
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

    update_gist_files(output_payload)
```

### 3. 定时工作流 `.github/workflows/check.yml`
在仓库创建 `.github/workflows/check.yml`：

```yaml
name: Auto VLESS IP Checker

on:
  schedule:
    # 每 12 小时自动运行一次（UTC 0点与12点，即北京时间早8点与晚8点）
    - cron: '0 */12 * * *'
  workflow_dispatch:

jobs:
  check:
    runs-on: ubuntu-latest
    steps:
      - name: Checkout repository
        uses: actions/checkout@v4

      - name: Set up Python
        uses: actions/setup-python@v5
        with:
          python-version: '3.11'

      - name: Install dependencies and Xray
        env:
          GH_TOKEN: ${{ secrets.GH_TOKEN }}
        run: |
          pip install -q requests pysocks
          gh release download -R XTLS/Xray-core -p "Xray-linux-64.zip"
          unzip -q Xray-linux-64.zip xray
          chmod +x xray

      - name: Run VLESS Speedtest and Update Gist
        env:
          GH_TOKEN: ${{ secrets.GH_TOKEN }}
          GIST_ID: ${{ secrets.GIST_ID }}
          VLESS_URI: ${{ secrets.VLESS_URI }}
        run: python check.py

      - name: Clean up workspace
        if: always()
        run: |
          rm -f Xray-linux-64.zip xray /tmp/xray_*.json
          rm -rf ~/.cache/pip
```

---

## 五、 EDtunnel 与 Clash 客户端接入

### 1. 永久固定输出直链
将以下链接中的 `<用户名>` 与 `<GIST_ID>` 替换为实际值，填入 EDtunnel 的优选 IP 接口变量中：

• 阿里云香港优选直链：
 https://gist.githubusercontent.com/<用户名>/<GIST_ID>/raw/al_valid.txt
 
• 搬瓦工洛杉矶优选直链：
 https://gist.githubusercontent.com/<用户名>/<GIST_ID>/raw/bwg_valid.txt   

2. Clash 推荐配置

• 订阅更新：在 Clash 订阅管理中设置 12 小时自动更新一次。
• 策略组选择：
	• 阿里香港池：推荐使用 ♻️ 自动选择（url-test）（容差建议设 150ms），由本地客户端自动锁定国内直连延迟最低的节点。
	• 搬瓦工美西池：推荐使用 🔯 故障转移（fallback），按排序死磕延迟最低的优质专线节点，断流时自动顺延切换。

