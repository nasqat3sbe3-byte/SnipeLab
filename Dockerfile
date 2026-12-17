FROM python:3.12-slim
WORKDIR /app
COPY requirements.txt .
RUN pip install --no-cache-dir -r requirements.txt
COPY main.py .
COPY economic_calendar.py .
COPY watch_journal.py .
COPY watch-plans.js .
COPY watch-plans.css .
COPY market_pulse.py .
COPY market_pulse.js .
COPY rebound_hunt.py .
COPY rebound_performance.py .
COPY rebound-hunt.js .
COPY risk_evidence.py .
COPY focus.py .
COPY hunt.py .
COPY quiet_hunt.py .
COPY quiet-hunt.html .
COPY hunt.html .
COPY focus_study.py .
COPY focus.html .
COPY dashboard.html .
COPY snipelab-icon-180.png .
COPY low_float.py .
COPY low_float.html .
COPY low_float.js .
COPY history.py .
COPY rsi.py .
COPY storage.py .
COPY event_rules.py .
COPY corporate_actions.py .
COPY support_chart.py .
COPY opportunities.py .
COPY opportunities.html .
ENV PYTHONUNBUFFERED=1
EXPOSE 8080
CMD ["uvicorn","main:app","--host","0.0.0.0","--port","8080"]

