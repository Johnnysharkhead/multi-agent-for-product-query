#!/bin/bash
# Docker run script with environment variables
# Usage: ./docker-run.sh

set -e

# Check if .env file exists
if [ ! -f .env ]; then
    echo "❌ Error: .env file not found"
    echo "Please create .env file from .env.example:"
    echo "  cp .env.example .env"
    exit 1
fi

# Colors for output
GREEN='\033[0;32m'
BLUE='\033[0;34m'
NC='\033[0m' # No Color

echo -e "${BLUE}🐳 Starting Axis PIA Assistant container...${NC}"

# Run container with environment variables
docker run -d \
    --name axis-pia-assistant \
    --env-file .env \
    -p 7860:7860 \
    -v "$(pwd)/feedback:/app/feedback" \
    -v "$(pwd)/exports:/app/exports" \
    --restart unless-stopped \
    axis-pia-assistant:latest

echo -e "${GREEN}✅ Container started successfully!${NC}"
echo ""
echo "📊 Access the application at: http://localhost:7860"
echo ""
echo "📝 Useful commands:"
echo "  View logs:     docker logs -f axis-pia-assistant"
echo "  Stop:          docker stop axis-pia-assistant"
echo "  Remove:        docker rm axis-pia-assistant"
echo "  Restart:       docker restart axis-pia-assistant"
echo ""
