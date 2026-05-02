#!/bin/bash
set -e

echo "🔧 Setting up Sentinel-X..."

# Check Python version
python3 --version

# Create venv
python3 -m venv venv
source venv/bin/activate

# Install deps
pip install --upgrade pip
pip install -r requirements.txt
pip install --no-deps fyers-apiv3==3.0.3

# Create required directories
mkdir -p data/db logs

# Setup .env if not exists
if [ ! -f .env ]; then
    cp .env.example .env
    echo "⚠️  .env created from template — fill in your credentials before running"
fi

echo "✅ Setup complete!"
echo "👉 Next: source venv/bin/activate && python main.py"
