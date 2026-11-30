# 发布与回归自动化

当前 Pages 站点由 `gh-pages` 分支的根目录发布，其中只有沙盒生产构建与许可文本。

这里的两个 YAML 文件是 GitHub Actions 模板。具有工作流管理权限的维护者可以将 `verify.yml` 放入 `.github/workflows/` 启用回归检查。若改用 `pages.yml`，还需将 Pages 的来源切换为 GitHub Actions。
