FROM python:3.12-slim

WORKDIR /app

COPY requirements.txt .
RUN pip install --no-cache-dir -r requirements.txt && \
    pip install --no-cache-dir --no-deps smartmoneyconcepts>=0.0.26

COPY . .

CMD ["python", "main.py"]
