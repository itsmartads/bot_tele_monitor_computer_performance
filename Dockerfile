# Base image
FROM python:3.11-slim

# Disable caching và buffering
ENV PYTHONDONTWRITEBYTECODE=1
ENV PYTHONUNBUFFERED=1
ENV PYTHONHASHSEED=0
ENV PIP_NO_CACHE_DIR=1

# Thư mục làm việc trong container
WORKDIR /app

# Cài dependency hệ thống (nếu có)
RUN apt-get update && apt-get install -y \
    build-essential \
    iputils-ping \
    dnsutils \
    curl \
    && rm -rf /var/lib/apt/lists/*

# Copy requirements trước để cache layer
COPY requirements.txt .

RUN pip install --no-cache-dir -r requirements.txt

# Copy source code
COPY . .

# Chạy bot với -u flag để unbuffered
CMD ["python", "-u", "main.py"]