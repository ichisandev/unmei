# Use the official Python base image with Python 3.10
FROM python:3.10-slim

WORKDIR /app

# Copy the required files
COPY setup.py main.py .env ./
COPY services ./services
COPY routers ./routers
COPY utils ./utils

# Install the Python dependencies
RUN pip install --no-cache-dir --upgrade pip && \
    pip install --no-cache-dir . 

# Run the main.py script
CMD ["python3", "main.py"]