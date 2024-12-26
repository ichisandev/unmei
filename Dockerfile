# Use the official Python base image with Python 3.10
FROM python:3.10-slim

# Install wget
RUN apt-get update && apt-get install -y wget

# Install other dependencies
RUN apt update && apt install -y unzip xvfb libxi6 libgconf-2-4

# Install Chrome Browser
RUN wget -q https://dl.google.com/linux/direct/google-chrome-stable_current_amd64.deb && \
    apt-get install -y ./google-chrome-stable_current_amd64.deb

# Install Chrome Driver
RUN wget https://chromedriver.storage.googleapis.com/114.0.5735.90/chromedriver_linux64.zip && \
    unzip chromedriver_linux64.zip && \
    mv chromedriver /usr/local/bin/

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