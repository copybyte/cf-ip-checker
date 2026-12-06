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

```

### 3. 定时工作流 `.github/workflows/check.yml`
在仓库创建 `.github/workflows/check.yml`：

```yaml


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

