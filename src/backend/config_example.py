# 复制本文件为 config_local.py 并填入你的 MySQL 密码
# config_local.py 已被 .gitignore 排除，不会提交到 GitHub
HOST = "127.0.0.1"
PORT = 3306
USER = "root"
PASSWORD = "你的MySQL密码"
DATABASE = "elder_care"

# Flask Session 签名密钥（必填其一：这里 或 环境变量 APP_SECRET_KEY），不少于 32 个字符。
# 生成：python -c "import secrets; print(secrets.token_hex(32))"
# 启动演示.bat 未设置环境变量时会为每次启动生成随机密钥（重启后需重新登录）。
# APP_SECRET_KEY = "把上面命令生成的随机串填在这里"
