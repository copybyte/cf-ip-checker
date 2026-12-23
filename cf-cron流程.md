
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

