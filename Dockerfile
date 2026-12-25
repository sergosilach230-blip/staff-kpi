FROM python:3.12-slim
RUN pip install --no-cache-dir tzdata
COPY app /app
CMD ["python","-u","/app/server.py"]
