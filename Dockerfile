FROM python:3.12-slim
RUN pip install --no-cache-dir tzdata 'pywebpush>=2,<3'
COPY app /app
CMD ["python","-u","/app/server.py"]
