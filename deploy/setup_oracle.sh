#!/bin/bash
# Oracle Cloud Free Tier (Ubuntu) 초기 설치 스크립트
# 사용법: 서버에 elliott_bot 폴더를 올린 뒤
#   cd ~/elliott_bot && bash deploy/setup_oracle.sh
set -e

echo "=== 1/4 시스템 패키지 ==="
sudo apt-get update -y
sudo apt-get install -y python3-venv python3-pip

echo "=== 2/4 가상환경 + 의존성 ==="
cd "$(dirname "$0")/.."
python3 -m venv venv
./venv/bin/pip install --upgrade pip
./venv/bin/pip install -r requirements.txt

echo "=== 3/4 .env 확인 ==="
if [ ! -f .env ]; then
  cp .env.example .env
  echo "⚠ .env 파일을 생성했습니다. 토큰/키를 채워넣으세요: nano .env"
fi

echo "=== 4/4 systemd 서비스 등록 (부팅 시 자동 시작 + 죽으면 자동 재시작) ==="
sudo cp deploy/elliott-bot.service /etc/systemd/system/
sudo systemctl daemon-reload
sudo systemctl enable elliott-bot

echo ""
echo "설치 완료! .env 설정 후 아래 명령으로 시작:"
echo "  sudo systemctl start elliott-bot      # 시작"
echo "  sudo systemctl status elliott-bot     # 상태 확인"
echo "  journalctl -u elliott-bot -f          # 실시간 로그"
