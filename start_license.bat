@echo off
rem 启动本地 CloakBrowser license server
rem 需要用 setup_keys.py 生成的 priv.pem 签发 scale 档令牌，
rem 配合已打入对应公钥的 chrome.dll
set "FAKE_LICENSE_KEY_FILE=%~dp0priv.pem"
set "FAKE_LICENSE_PORT=8010"
set "FAKE_LICENSE_PLAN=scale"
cd /d "%~dp0"
python license_server.py
