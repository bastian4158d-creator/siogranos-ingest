# Get arg with default value
ARG environment=dev

# Use official Python image
FROM python:3.12-slim

# Set working directory
WORKDIR /app

# Copy requirements from src folder
COPY src/requirements.txt .

# Install dependencies
RUN pip install --no-cache-dir -r requirements.txt

# Copy the Python files from src folder
COPY src/ .

# Run the script
CMD ["python", "download_upload.py"]
