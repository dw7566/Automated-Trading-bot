# 24시간 무료 서버 배포 가이드 (Oracle Cloud Free Tier)

컴퓨터를 꺼도 봇이 계속 돌아가게 하는 전체 과정. 처음부터 끝까지 약 30~40분.

---

## 0. 권장 로드맵 (이 순서를 지키세요)

| 단계 | 모드 | 기간 | 목적 |
|---|---|---|---|
| 1 | `MODE=paper` | 최소 2주 | 실시세 기반 가상 체결로 전략 검증 |
| 2 | `MODE=real` + `BINANCE_DEMO=1` | 1주 | 실제 주문 API 경로까지 가짜 돈으로 검증 |
| 3 | `MODE=real` 소액 | — | 잃어도 되는 금액으로만 시작 |

페이퍼에서 수익이 안 나면 실전에서도 안 납니다. 단계를 건너뛰지 마세요.

---

## 1. Oracle Cloud 가입 + 무료 서버 생성

1. https://cloud.oracle.com → **Start for free** 가입
   - 해외결제 가능한 카드 필요 (인증용, 과금 안 됨 — Always Free 범위만 쓰면 평생 무료)
   - 리전은 **South Korea Central (Seoul)** 선택
2. 콘솔 → **Compute → Instances → Create Instance**
   - Image: **Ubuntu 24.04**
   - Shape: **Ampere A1.Flex** (1 OCPU / 6GB — Always Free)
     - A1이 품절이면 **VM.Standard.E2.1.Micro** (1GB)도 충분함
   - **SSH 키**: "Save private key" 눌러서 `.key` 파일 다운로드 (잃어버리면 접속 불가!)
3. 생성 완료 후 **Public IP** 메모

## 2. 서버 접속

윈도우 PowerShell / 맥 터미널에서:
```bash
chmod 400 다운받은키.key        # 맥/리눅스만
ssh -i 다운받은키.key ubuntu@<Public_IP>
```

## 3. 봇 업로드 + 설치

내 컴퓨터에서 (zip이 있는 폴더에서):
```bash
scp -i 다운받은키.key elliott_bot_telegram.zip ubuntu@<Public_IP>:~
```

서버에서:
```bash
sudo apt install -y unzip
unzip elliott_bot_telegram.zip
cd elliott_bot
bash deploy/setup_oracle.sh
```

## 4. 텔레그램 봇 만들기 (5분)

1. 텔레그램에서 **@BotFather** 검색 → `/newbot` → 이름 정하기 → **토큰** 복사
2. **@userinfobot** 검색 → 아무 말이나 보내면 **내 chat id**를 알려줌
3. 서버에서 설정 입력:
```bash
nano .env
```
   - `TELEGRAM_BOT_TOKEN`, `TELEGRAM_CHAT_ID` 채우기
   - 처음엔 `MODE=paper` 그대로 둘 것
   - 저장: `Ctrl+O` → Enter → `Ctrl+X`

## 5. 시작

```bash
sudo systemctl start elliott-bot
sudo systemctl status elliott-bot      # active (running) 확인
```

이제 텔레그램에서 내 봇에게 `/run` 을 보내면 매매 시작.
서버가 재부팅돼도, 봇이 죽어도 systemd가 자동으로 되살립니다.
`AUTO_START=1`이면 재시작 시 매매도 자동 재개됩니다.

### 운영 명령어 (서버)
```bash
journalctl -u elliott-bot -f           # 실시간 로그
sudo systemctl restart elliott-bot     # 재시작 (.env 수정 후)
sudo systemctl stop elliott-bot        # 정지
```

### 운영 명령어 (텔레그램)
`/status` 포지션·손익 | `/pause` `/resume` 진입 제어 | `/close` 긴급 청산 | `/report` 거래 요약 | `/stop` 정지

---

## 6. 테스트넷 → 실전 전환

**바이낸스 데모 트레이딩** (가짜 돈, 권장 2단계):
1. binance.com 로그인 → 우측 상단 프로필 → **Demo Trading** → API Management → Create API
2. `.env`에서:
   ```
   MODE=real
   BINANCE_DEMO=1
   BINANCE_API_KEY=데모키
   BINANCE_SECRET=데모시크릿
   ```
3. `sudo systemctl restart elliott-bot`

⚠ 데모 키와 실거래 키는 완전히 별개입니다. `BINANCE_DEMO=1`이면 봇이
demo-api.binance.com으로 접속하고, 실전 전환 시에는 `BINANCE_DEMO=0` +
실거래 키로 바꿔야 합니다. 데모 잔고는 매월 초기화됩니다.

**실전 전환 시 보안 수칙 (중요)**:
- API 키 발급 시 **출금(withdrawal) 권한은 절대 켜지 말 것** — 조회+거래만
- **업비트는 IP 화이트리스트 필수**: 업비트 마이페이지 → Open API 관리에서 서버의 Public IP 등록
- 바이낸스도 "Restrict access to trusted IPs"에 서버 IP 등록 권장
- `.env` 파일은 절대 깃허브 등에 올리지 말 것

---

## 자주 발생하는 문제

| 증상 | 해결 |
|---|---|
| A1 인스턴스 "Out of capacity" | 시간 바꿔서 재시도하거나 E2.1.Micro로 생성 |
| 봇이 텔레그램에 응답 없음 | `journalctl -u elliott-bot -n 50` 으로 에러 확인, 토큰/chat id 재확인 |
| 업비트 주문 시 인증 오류 | IP 화이트리스트에 서버 IP 등록했는지 확인 |
| `/stop` 후에도 포지션 남음 | 봇은 포지션을 강제 청산하지 않음 — `/close` 먼저, 또는 거래소 앱에서 수동 청산 |

## 코인 추가 방법
- 파워쉘 실행
- ssh -i "<YOUR_KEY_PATH>\<YOUR_KEY>.key" ubuntu@<SERVER_IP>
- cd ~/elliott_bot
- nano ~/elliott_bot/.env
- 이런식으로 진행해서 추가
 
## 업데이트 zip다운받고 할일

1. PowerShell 열기 — 윈도우 키 → "PowerShell" 검색 → 실행.
2. zip을 서버로 전송 (파일명에 괄호가 있어서 따옴표 필수):
- cd ~\Downloads
- scp -i <YOUR_KEY>.key "내가 다운받은 폴더 이름 복사.zip" ubuntu@<SERVER_IP>:~/elliott_bot_telegram.zip
- scp -i <YOUR_KEY>.key "elliott_bot_telegram (6).zip" ubuntu@<SERVER_IP>:~/elliott_bot_telegram.zip
3. 서버 접속:
- ssh -i <YOUR_KEY>.key ubuntu@<SERVER_IP>
4. 기존 코드 삭제 후 새 버전 풀기 (.env 설정과 logs 거래기록은 지워지지 않아요):
- bashcd ~
- rm -rf elliott_bot/elliott elliott_bot/deploy elliott_bot/*.py
- unzip -o elliott_bot_telegram.zip
5. 설정을 확인:
- nano ~/elliott_bot/.env
6. 업데이트 된건지 확인
- grep -c "BinanceFuturesAdapter" ~/elliott_bot/elliott/exchange.py
- 1 이상이 나오면 새 코드 적용된 거예요(0이면 unzip이 안 된 것).
7. 확인되면 재시작
- sudo systemctl restart elliott-bot
- journalctl -u elliott-bot -n 20 --no-pager