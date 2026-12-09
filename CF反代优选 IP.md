#### 一、 FOFA 精准搜索语法汇总（已剔除 80 与 8080 端口）

1. **阿里云中国香港反代 Cloudflare（超低延迟）**

   text

   ```yaml
   asn="45102" && country="HK" && server=="cloudflare" && port!="80" && port!="8080"
   ```

   请谨慎使用此类代码。

   *(注：若需搜索阿里云亚太全区，去掉 `&& country="HK"` 即可)*

   

2. **搬瓦工美国洛杉矶反代 Cloudflare（CN2 GIA 大带宽专线）**

   text

   ```yaml
   asn="25820" && country="US" && city="Los Angeles" && server=="cloudflare" && port!="80" && port!="8080"
   ```

   请谨慎使用此类代码。

   

3. **数据导出与 Excel/WPS 批量清洗格式**

   - 将 FOFA 导出或复制的 IP（A 列）与端口（B 列）粘贴进表格，在 C1 输入公式并向下填充，最后使用「数据 -> 删除重复值」去重：
     - 阿里原料格式：`=A1&":"&B1&"#阿里HK"`
     - 瓦工原料格式：`=A1&":"&B1&"#瓦工LA"`

------

#### 二、 GitHub Gist 准备（双源只读底库 + 双输出直链）

1. **生成操作密钥（Token）**：
   - 登录 GitHub -> 点击右上角头像 -> **Settings** -> 左侧底部 **Developer settings** -> **Personal access tokens** -> **Tokens (classic)** -> **Generate new token (classic)**。
   - 勾选 **`gist`** 权限 -> 设置永不过期并生成 -> 复制保存 `ghp_` 开头的密钥。
2. **创建 Gist 原料库**：
   - 访问 `https://github.com`，新建一个私密 Gist（**Create secret gist**）。
   - 在同一个 Gist 内创建以下两个**无后缀只读原料文件**（分别粘贴对应清洗好的 IP 列表）：
     - 文件 1 名称：**`al_ip`**（放入阿里香港 IP）
     - 文件 2 名称：**`bwg_ip`**（放入搬瓦工洛杉矶 IP）
   - 记录浏览器网址末尾的 32 位 **Gist ID**（例如 `d8ecb83b08be1ec17aaf3e93be07e4d4`）。

------

#### 三、 GitHub Actions 全自动 VLESS 真连接测速部署

1. **创建私密仓库与环境变量**：
   - 新建一个 **Private（私密）** 仓库（如 `cf-ip-checker`）。
   - 进入仓库 **Settings -> Secrets and variables -> Actions**，添加以下 **3 个 Repository secrets**：
     - `GH_TOKEN`：填入你的 `ghp_...` 密钥
     - `GIST_ID`：填入你的 Gist ID（如 `d8ecb83b08be1ec17aaf3e93be07e4d4`）
     - `VLESS_URI`：填入从 3x-ui 面板复制的原始 `vless://...` 节点链接
2. **创建核心测速脚本 `check.py`**：
   - 在仓库根目录新建 `check.py`（实现读取 `al_ip` 与 `bwg_ip` -> 调用 Xray 并发真连接测速 -> 剔除 `-1` 及超阈值节点 -> 附带实测毫秒备注并按延迟排序截取前 100 个 -> 独立生成 `al_valid.txt` 和 `bwg_valid.txt`）：

python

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

# ================= 直接在这里修改开关和数量变量 =================
ENABLE_AL = True     # 阿里优选测速开关：True = 开启测速，False = 关闭（跳过不测）
ENABLE_BWG = True    # 搬瓦工优选测速开关：True = 开启测速，False = 关闭（跳过不测）

AL_LIMIT = 30        # 阿里优选截取前多少个
BWG_LIMIT = 50       # 搬瓦工优选截取前多少个

AL_MAX_MS = 1500     # 阿里优选最大允许延迟 (ms)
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
        # 名称与编号之间加上短横线，输出如：瓦工LA-03
        valid_ips = [f"{item[1]}-{idx:02d}" for idx, item in enumerate(top_results, start=1)]

        print(f"[{src_name}] 测速完成！合格存活: {len(valid_results)} 个，截取前 {len(valid_ips)} 个写入 {out_name}")

        if valid_ips:
            output_payload[out_name] = {"content": "\n".join(valid_ips)}

    update_gist_files(output_payload)

```

请谨慎使用此类代码。

1. **创建定时工作流 `.github/workflows/check.yml`**：
   - 在仓库创建 `.github/workflows/check.yml`（每 12 小时自动运行，并在结束后自动清理工作区）：

yaml

```yaml
name: Auto VLESS IP Checker

on:
  schedule:
    # 每天 UTC 23:00 自动运行一次（即北京时间每天早上 07:00）
    - cron: '0 23 * * *'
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

      - name: Install Python dependencies
        run: pip install requests pysocks

      - name: Download Xray-core
        env:
          GH_TOKEN: ${{ github.token }}
        run: |
          gh release download -R XTLS/Xray-core -p "Xray-linux-64.zip"
          unzip -q Xray-linux-64.zip xray
          chmod +x xray

      - name: Run VLESS Speedtest and Update Gist
        env:
          GH_TOKEN: ${{ secrets.GH_TOKEN }}
          GIST_ID: ${{ secrets.GIST_ID }}
          VLESS_URI: ${{ secrets.VLESS_URI }}
        run: python check.py
```

请谨慎使用此类代码。

------

#### 四、 EDtunnel 与 Clash 最终接入用法

1. **获取两个永久输出直链**（将 `<你的用户名>` 和 `<GIST_ID>` 替换为实际值）：
   - **阿里香港优选直链**：`https://githubusercontent.com<你的用户名>/<GIST_ID>/raw/al_valid.txt`
   - **搬瓦工洛杉矶优选直链**：`https://githubusercontent.com<你的用户名>/<GIST_ID>/raw/bwg_valid.txt`
2. **接入与日常使用**：
   - 将上述直链填入 **EDtunnel** 的优选接口变量生成 Clash 订阅。
   - 在 **Clash** 订阅设置中开启 **12 小时自动更新**，并在代理页面选择 **`♻️ 自动选择`（`url-test`）** 或 **`🔯 故障转移`（`fallback`）**，即可实现全自动筛选、自动换血与无感切换。
  

# 使用 Cloudflare Workers 实现 GitHub Actions 准时定时触发

## 背景说明

GitHub Actions 原生的 `schedule`（Cron 定时任务）在免费版中属于低优先级队列，高峰期经常出现数小时的排队延迟甚至静默跳过。

通过 **Cloudflare Workers Cron Triggers** 调用 GitHub 官方的 `workflow_dispatch` API 接口，可以进入高优先级触发队列，实现**零延迟、每天准点（误差秒级）**自动执行工作流。

---

## 第一步：配置 GitHub 工作流文件

确保仓库中的工作流文件（如 `.github/workflows/check.yml`）已开启 `workflow_dispatch` 手动/API 触发方式，并移除原生的 `schedule` 避免重复运行：

```yaml
on:
  workflow_dispatch:
```

---

## 第二步：生成 GitHub 访问令牌（Token）

1. 登录 GitHub，点击右上角头像 -> **Settings** -> 左侧最底部 **Developer settings**。
2. 选择 **Personal access tokens** -> **Fine-grained tokens** -> **Generate new token**（如需永久有效，可选择 `Tokens (classic)` 并勾选 `workflow` 权限及 `No expiration`）。
3. 填写以下配置：
   - **Token name**：自定义名称（如 `cf-worker`）
   - **Expiration**：选择有效期（如 `Custom` 自定义 1 年）
   - **Repository access**：选择 **Only select repositories**，勾选目标仓库（如 `cf-ip-checker`）
   - **Permissions**：展开 **Repository permissions** -> 找到 **Actions** -> 设置为 **Read and write**
4. 点击 **Generate token**，立即复制生成的密钥字符串并妥善保存。

---

## 第三步：创建 Cloudflare Worker

1. 登录 [Cloudflare 控制台](https://cloudflare.com)，进入左侧 **计算 (Workers) / Workers 和 Pages**。
2. 点击 **创建** -> **创建 Worker**，输入名称（如 `github-cron`）并点击 **部署**。
3. 点击 **编辑代码**，清空默认内容并粘贴以下代码（请根据实际情况核对用户名、仓库名及工作流文件名）：

```javascript
export default {
  async scheduled(event, env, ctx) {
    const apiBase = "https://api." + "github.com";
    const url = `${apiBase}/repos/copybyte/cf-ip-checker/actions/workflows/check.yml/dispatches`;
    
    const response = await fetch(url, {
      method: "POST",
      headers: {
        "Accept": "application/vnd.github+json",
        "Authorization": `Bearer ${env.GH_TOKEN}`,
        "User-Agent": "Cloudflare-Worker"
      },
      body: JSON.stringify({ ref: "main" })
    });
    console.log("GitHub API 状态码:", response.status);
  }
};
```

4. 点击右上角 **部署（Deploy）** 保存代码。

---

## 第四步：绑定环境变量与定时触发器

进入该 Worker 的 **设置（Settings）** 页面完成以下两项配置：

### 1. 添加 Token 密钥
- 找到 **变量和机密（Variables and Secrets）** -> 点击 **添加**。
- **类型**：选择 `Secret`（机密）
- **变量名称**：`GH_TOKEN`
- **值**：粘贴第二步生成的 GitHub Token
- 点击 **部署/保存**。

### 2. 设置 Cron 定时触发
- 找到 **触发器事件（Trigger Events）** -> 点击 **添加 Cron 触发器**。
- 输入 Cron 表达式（注意：**Cloudflare 统一使用 UTC 时间**）：
  ```text
  35 22 * * *
  ```
  *(注：UTC `22:35` 对应北京时间每天早上 `06:35`)*
- 点击 **添加触发器** 保存。

---

## 第五步：测试验证

1. 在 Worker 代码编辑器的右侧预览面板顶部，点击**时钟图标**（Cron 定时测试）。
2. 点击 **触发计划事件（Trigger Scheduled Event）**。
3. 查看下方控制台（CONSOLE），若输出 **`GitHub API 状态码: 204`**，且 GitHub 仓库的 **Actions** 页面出现一条新的 `Manually run` 运行记录，即代表全部配置成功。
