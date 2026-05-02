FROM python:3.12-slim

WORKDIR /app

# System deps - exclude linux-libc-dev which has mirror issues
RUN apt-get update && apt-get install -y \
    gcc g++ libffi-dev libssl-dev git \
    --no-install-recommends \
    -o Dpkg::Options::="--force-overwrite" \
    && apt-get remove -y linux-libc-dev || true \
    && rm -rf /var/lib/apt/lists/*

# Install Python deps
COPY requirements.txt .
RUN pip install --upgrade pip && \
    pip install -r requirements.txt && \
    pip install --no-deps fyers-apiv3==3.0.3

# Copy project
COPY . .

# Create required dirs
RUN mkdir -p data/db logs

CMD ["python", "main.py"]
