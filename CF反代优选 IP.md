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

见check.py
```

请谨慎使用此类代码。

1. **创建定时工作流 `.github/workflows/check.yml`**：
   - 在仓库创建 `.github/workflows/check.yml`（每 12 小时自动运行，并在结束后自动清理工作区）：

见check.yml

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
