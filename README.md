#  Cloudflare反代IP自动测速
> 基于 **FOFA 精准挖掘 + GitHub Gist 托管 + GitHub Actions 云端 Xray 真连接测速** 的全自动节点保活流水线。实现零本地干预、自动剔除失效（`-1`）及高延迟节点、按真连接延迟排序并定时分发至 EDtunnel / Clash。

## 一、 FOFA 精准搜索与数据处理

### 1. FOFA 搜索语法
* **搬瓦工洛杉矶反代 Cloudflare（排除 80 与 8080 端口）**
  ```text
  asn="25820" && country="US" && city="Los Angeles" && server=="cloudflare" && port!="80" && port!="8080"
  ```
* **DMIT洛杉矶反代 Cloudflare（排除 80 与 8080 端口）**
  ```text
  (asn="906" || asn="32519" || asn="54574") && country="US" && city="Los Angeles" && server=="cloudflare" && port!="80" && port!="8080"
  ```
* **阿里云香港反代 Cloudflare（端口为443，给域名优选加速）**
  ```text
  (asn="37963" || asn="45102" || asn="24429") && region="HK" && server=="cloudflare" && port="443"
  ```  
* **阿里云大陆（不含香港）反代 Cloudflare（端口为443）**
  ```text
  (asn="37963" || asn="45102" || asn="24429") && country="CN" && region!="HK" && server=="cloudflare" && port="443"
  ```  
  
### 2. Excel / WPS 批量格式化与去重
将 FOFA 导出或复制的 IP（A 列）与端口（B 列）粘贴进表格，在 C1 输入公式并向下填充，随后使用 **「数据 -> 删除重复值」** 去重：
* **源文件格式**：
  ```excel
  =A1&":"&B1&"#搬瓦工"
  ```
* `#` 后面的名称用于分组和保存，需与运行时填写的名称一致（如 `搬瓦工`、`DMIT`、`阿里CN`、`阿里HK`），按数据来源修改公式即可。
  ---

## 二、 GitHub Gist 仓库配置

### 1. 申请 Personal Access Token
1. 进入 GitHub **Settings -> Developer settings -> Personal access tokens -> Tokens (classic)**。
2. 点击 **Generate new token (classic)**，仅勾选 **`gist`** 权限，建议有效期设为 `No expiration`。
3. 生成后复制保存 `ghp_` 开头的密钥。
---

### 2. 创建 Gist 原料库
1. 访问 `https://gist.github.com`，右上角+号，分别新建3个私密 Gist（Source、 Valid、 Last）。
2. 在每个 Gist 下创建两个 txt 文件（分别对应国内和国外，文件名见下方“现在的流程”表格）。`source_*.txt` 填入原始 IP，其余可先写任意占位文字。
3. 记录浏览器地址栏末尾的 32 位 **Gist ID**（例如 `xxxxxxxxxxxxxxxxxxxxxxxxxxxxxxxx`）。
---

### 3. 配置仓库 Secrets

1. 进入 **Settings -> Secrets and variables -> Actions**，添加以下 **5 个 Repository secrets**：

| 名称             | 说明                          | 示例值                                      |
| ---------------- | ---------------------------- |---------------------------------------------|
| `GH_TOKEN`       |拥有 `gist` 权限的 GitHub Token|`ghp_xxxxxxxxxxxxxxxxxxxx`                   |
| `VLESS_URI`      | 节点链接（仅支持 WS + TLS）    |`vless://uuid@domain:443?encryption=none...` |
| `SOURCE_GIST_ID` | 原始 IP 所在 Gist             |`xxxxxxxxxxxxxxxxxxxxxxxxxxxxxxxx`           |
| `VALID_GIST_ID`  | 粗筛结果 Gist                 |`xxxxxxxxxxxxxxxxxxxxxxxxxxxxxxxx`           |
| `LAST_GIST_ID`   | 最终结果 Gist                 |`xxxxxxxxxxxxxxxxxxxxxxxxxxxxxxxx`           |


---

## 三、 现在的流程
```mermaid
flowchart LR
    A["SOURCE_GIST_ID<br/>source_*.txt"] -->|scan.py 粗筛| B["VALID_GIST_ID<br/>valid_*.txt"]
    B -->|check.py 精测排序| C["LAST_GIST_ID<br/>last_*.txt"]
```

| 类别 | 原始                     | 粗筛结果                | 最终结果               |
| ---- | ------------------------ | ----------------------- | ---------------------- |
| 国内 | `source_domestic_ip.txt` | `valid_domestic_ip.txt` | `last_domestic_ip.txt` |
| 海外 | `source_overseas_ip.txt` | `valid_overseas_ip.txt` | `last_overseas_ip.txt` |

## 四、 文件位置

```text
├── scan.py
├── check.py
└── .github/workflows/
    ├── scan.yml
    └── check.yml
```

## 五、 使用方法

1. 手动运行 **VLESS IP Scan**（偶尔运行）。
2. 手动运行 **Auto VLESS IP Checker**（经常运行）。

| 参数             | 默认值                | 适用    |
| ---------------- | --------------------- | ------- |
| Xray 版本        | `v26.12.22`           | 两个    |
| 测速国内 IP      | 关闭                  | 两个    |
| 测速海外 IP      | 开启                  | 两个    |
| 并发数 / 超时    | 30 / 5 秒             | Scan    |
| 国内名称和数量   | `阿里CN=20,阿里HK=20` | Checker |
| 海外名称和数量   | `搬瓦工=25,DMIT=12`   | Checker |

Checker 固定使用：并发 15、超时 4 秒，最大延迟国内 3600 ms、海外 1000 ms。

## 六、 保存规则

### 粗筛结果 `valid_*.txt`
- 只追加不删除，与原有内容合并后按 `IP:端口` 去重，重复时保留最早的一行。
- 保存前按名称分组；失效 IP 需要时手动清理。

### 最终结果 `last_*.txt`
- 只保存输入框里写到的名称，各取延迟最低的 N 个，组内从 01 编号；各组按填写顺序排列。例如 `搬瓦工=25,DMIT=12`（想让 DMIT 排前面，把输入框改成 DMIT=12,搬瓦工=25 就行）：
  ```text
  搬瓦工01～搬瓦工25
  DMIT01～DMIT12
  ```
- 名称和数量用 `=` 连接，多项之间用中英文逗号分隔，名称不区分大小写。
- 某个名称合格的不足 N 个，就有几个保存几个；一个都没通则从结果中去掉。
- 某一类全部没通，或所有名称都没匹配上时，不覆盖原文件。
  
## 七、 注意事项

- 日志按名称分组显示全部合格结果，可照抄 `【】` 里的名称填写。
- 测速在 GitHub 服务器上进行，延迟不代表本地实际速度。
- WebSocket 传输已被 Xray 标记为弃用，以后需考虑迁移到 XHTTP（服务端和脚本要一起改）。
- 升级 Xray 版本后先手动测试，全部为 0 时查看日志里的 `❌`。
- 不要把 Token、UUID、节点域名、Gist ID 提交到仓库。
