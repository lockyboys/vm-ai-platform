# crontab/global_stock_agent.py
# 기존 크론 경로에서 실행해도 새 주식 에이전트의 동일한 main()을 호출한다.
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from stock_agent.global_stock_agent import (  # 2026-12-09 stack_agent → stock_agent 폴더명 변경
    accept, analyse, build_app, common_period, gemini_key, main, price_score, ranking_key, render,
)

if __name__ == "__main__":
    main()
