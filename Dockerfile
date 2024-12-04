# Use the official Python base image with Python 3.10
FROM python:3.10-slim

WORKDIR /app

# Copy the required files
COPY setup.py main.py ./
COPY services ./services
COPY .env ./.env

# Install the Python dependencies
RUN pip install --no-cache-dir --upgrade pip && \
    pip install --no-cache-dir . 

# Run the main.py script
# ENTRYPOINT ["uvicorn", "main:app"]
CMD ["python3", "main.py",]