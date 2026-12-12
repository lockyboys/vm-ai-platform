# crontab/run_telegram_report.py
# 완성된 보고서를 표준 입력으로 받아 프로젝트에 설정된 텔레그램 채팅에 전송하는 단독 실행 파일이다.
"""표준 입력으로 받은 보고서를 설정된 텔레그램 채팅에 한 번 전송한다."""
import sys
from pathlib import Path

from dotenv import dotenv_values

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))
from common.common_function import send_telegram_message


# 본문 길이와 수신 설정을 검증해 한 번 발송하고 성공 시 메시지 ID만 출력한다.
def main():
    message = sys.stdin.read().strip()
    if not message or len(message) > 4000:
        raise SystemExit("메시지는 1~4000자여야 합니다.")
    settings = dotenv_values(ROOT / ".env", interpolate=False)
    token = settings.get("TELEGRAM_BOT_TOKEN")
    chat = settings.get("TELEGRAM_CHAT_ID")
    if not token or not chat:
        raise SystemExit("텔레그램 수신 설정을 확인하세요.")
    try:
        reply = send_telegram_message(message, bot_token=token, chat_id=chat)
    except Exception as exc:
        # 예외 원문에는 인증 정보가 들어갈 수 있어 유형만 출력한다.
        raise SystemExit(type(exc).__name__) from None
    message_id = (reply.get("result") or {}).get("message_id")
    if reply.get("ok") is not True or not isinstance(message_id, int) or message_id <= 0:
        raise SystemExit("메시지 ID 미확인")
    print(f"Telegram OK message_id={message_id}")


if __name__ == "__main__":
    main()
