#  Cloudflare优选IP自动测速
> 基于 **FOFA 精准挖掘 + GitHub Gist 托管 + GitHub Actions 云端 Xray 真连接测速** 的全自动节点保活流水线。实现零本地干预、自动剔除失效（`-1`）及高延迟节点、按真连接延迟排序并定时分发至 EDtunnel / Clash。

## 一、 FOFA 精准搜素与数据处理

### 1. FOFA 搜索语法

* **阿里云香港反代 Cloudflare（排除 80 与 8080 端口）**
  ```text
  asn="45102" && country="HK" && server=="cloudflare" && port!="80" && port!="8080"
  ```
* **搬瓦工洛杉矶反代 Cloudflare（排除 80 与 8080 端口）**
  ```text
  asn="25820" && country="US" && city="Los Angeles" && server=="cloudflare" && port!="80" && port!="8080"
  ```
* **DMIT洛杉矶反代 Cloudflare（排除 80 与 8080 端口）**
  ```text
  (asn="906" || asn="32519" || asn="54574") && country="US" && city="Los Angeles" && server=="cloudflare" && port!="80" && port!="8080"
  ```
* **阿里云大陆（不含香港）反代 Cloudflare（端口为443，给域名优选加速）**
  ```text
  (asn="45102" || asn="37963" || asn="134963") && country="CN" && region!="HK" && server=="cloudflare" && port="443"
  ```  
* **联通和电信反代（不含香港）反代 Cloudflare（端口为443）**
  ```text
  (asn="4134" || asn="4812" || asn="4837" || asn="9929") && country="CN" && region!="HK" && server=="cloudflare" && port="443"
  ```
  
### 2. Excel / WPS 批量格式化与去重
将 FOFA 导出或复制的 IP（A 列）与端口（B 列）粘贴进表格，在 C1 输入公式并向下填充，随后使用 **「数据 -> 删除重复值」** 去重：
* **源文件格式**：
  ```excel
  =A1&":"&B1&"#瓦工LA"
  ```
  ---

## 二、 GitHub Gist 仓库配置

### 1. 申请 Personal Access Token
1. 进入 GitHub **Settings -> Developer settings -> Personal access tokens -> Tokens (classic)**。
2. 点击 **Generate new token (classic)**，仅勾选 **`gist`** 权限，建议有效期设为 `No expiration`。
3. 生成后复制保存 `ghp_` 开头的密钥。
---

### 2. 创建 Gist 原料库
1. 访问 `https://gist.github.com`，右上角+号，分别新建3个私密 Gist（Source、 Valid、 Last）。
2. 在每个一个 Gist 下创建两个txt文件（domestic_ip、overseas_ip），分别存放国内和国外的 IP。
3. 记录浏览器地址栏末尾的 32 位 **Gist ID**（例如 `d8ecb83b08be1ec17aaf3e93be07e4d4`）。
---

### 3. 配置仓库 Secrets

1. 进入 **Settings -> Secrets and variables -> Actions**，添加以下 **5 个 Repository secrets**：

| 名称             | 说明                          | 示例值                                      |
| ---------------- | ---------------------------- |---------------------------------------------|
| `GH_TOKEN`       |拥有 `gist` 权限的 GitHub Token|`ghp_xxxxxxxxxxxxxxxxxxxx`                   |
| `VLESS_URI`      | 节点链接（仅支持 WS + TLS）    |`vless://uuid@domain:443?encryption=none...` |
| `SOURCE_GIST_ID` | 原始 IP 所在 Gist             |`d8ecb83b08be1ec17aaf3e93be07e4d4`           |
| `VALID_GIST_ID`  | 粗筛结果 Gist                 |`d8ecb83b08be1ec17aaf3e93be07e4d4`           |
| `LAST_GIST_ID`   | 最终结果 Gist                 |`d8ecb83b08be1ec17aaf3e93be07e4d4`           |


## 4. 现在的流程
```mermaid
flowchart LR
    A["SOURCE_GIST_ID<br/>source_*.txt"] -->|scan.py 粗筛| B["VALID_GIST_ID<br/>valid_*.txt"]
    B -->|check.py 精测排序| C["LAST_GIST_ID<br/>last_*.txt"]
```

| 类别 | 原始                     | 粗筛结果                | 最终结果               |
| ---- | ------------------------ | ----------------------- | ---------------------- |
| 国内 | `source_domestic_ip.txt` | `valid_domestic_ip.txt` | `last_domestic_ip.txt` |
| 海外 | `source_overseas_ip.txt` | `valid_overseas_ip.txt` | `last_overseas_ip.txt` |

## 5. 文件位置

```text
├── scan.py
├── check.py
└── .github/workflows/
    ├── scan.yml
    └── check.yml
```

## 6. 使用方法

1. 手动运行 **VLESS IP Scan**（偶尔运行）。
2. 手动运行 **Auto VLESS IP Checker**（经常运行）。

| 参数                | 默认值      | 适用    |
| ------------------- | ----------- | ------- |
| Xray 版本           | `v26.12.22` | 两个    |
| 测速国内 IP         | 关闭        | 两个    |
| 测速海外 IP         | 开启        | 两个    |
| 并发数 / 超时       | 30 / 5 秒   | Scan    |
| 国内 / 海外保存数量 | 8 / 32      | Checker |

Checker 固定使用：并发 15、超时 3 秒，最大延迟国内 3000 ms、海外 1000 ms。

## 8. 注意事项

- `valid_*.txt` 只追加不删除，按 `IP:端口` 去重；失效 IP 需要时手动清理。
- 某一类结果为 0 时不写入，保留原文件。
- 测速在 GitHub 服务器上进行，延迟不代表本地实际速度。
- 源文件有备注则沿用并加序号，没有备注只加序号。
- WebSocket 传输已被 Xray 标记为弃用，以后需考虑迁移到 XHTTP（服务端和脚本要一起改）。
- 升级 Xray 版本后先手动测试，全部为 0 时查看日志里的 `❌`。
- 不要把 Token、UUID、节点域名提交到仓库。
- 现在每个名称各取 N 个，组内按延迟排序，从 01 编号。例如 N 设为 8 时： 
  ```
  腾讯01～腾讯08
  阿里01～阿里08
  阿里CN01～阿里CN08
  ```
- 某个名称合格的不足 N 个，就有几个保存几个。
- 需要注意，总数现在是“名称个数 × N”。国内默认每个名称 8 个，海外默认每个名称 32 个
- 如果海外有多种备注，结果会比以前多，可以在运行时调小。没有备注的 IP 会算作单独一组。

