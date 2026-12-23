FROM python:3.12-slim
WORKDIR /app
COPY requirements.txt .
RUN pip install --no-cache-dir -r requirements.txt
COPY jarvis ./jarvis
ENV JARVIS_HOST=0.0.0.0 JARVIS_PORT=8100 JARVIS_DATA_DIR=/data JARVIS_NO_BROWSER=1
VOLUME /data
EXPOSE 8100
CMD ["python", "-m", "jarvis"]
