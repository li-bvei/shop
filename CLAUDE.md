# shop（店铺管理系统）

每个新窗口先读本文件，再读 `STATUS.md`。做完一项工作就更新 `STATUS.md`。

## 必读顺序
1. `STATUS.md`
2. `docs/ai-handoff/00_INDEX.md` 和 `01_CURRENT_STATE.md`
3. 部署前读 `docs/ai-handoff/04_DEPLOYMENT_RUNBOOK.md`
4. 历史流水账在 `开发进度.md`

## 本地启动
- 前端：`npm run dev --prefix store-admin-frontend`（已配置 `.claude/launch.json`，名称 `store-admin-frontend`）
- 后端：`store-admin-backend/venv/bin/python manage.py runserver`（在 `store-admin-backend` 目录）
- 本地测试账号：见 `测试账号.md`（已被 Git 忽略，含初始化账号密码的命令）

## 部署
- 服务器目录：`/www/wwwroot/shop`，GitHub：`git@github.com:li-bvei/shop.git`，分支 `main`
- 推荐步骤（以 runbook 为准）：
  ```
  cd /www/wwwroot/shop
  git pull --ff-only origin main
  docker compose build backend frontend
  docker compose run --rm backend python manage.py migrate
  docker compose up -d
  ```
- 不要用 `deploy.sh`：它含 `git reset --hard`，会丢弃服务器上的改动
- 有 migration 时 `docker compose up` 不会自动迁移，必须手动 migrate

## 规则
- 账号密码只放 `测试账号.md`，不要写进会提交的文件
