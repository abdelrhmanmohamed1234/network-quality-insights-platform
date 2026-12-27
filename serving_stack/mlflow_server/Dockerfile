FROM python:3.13-slim

ENV HOME=/tmp
RUN pip install --no-cache-dir mlflow==3.19.0 "psycopg[binary]==3.3.11" "boto3==1.45.8" \
    && pip uninstall -y pip \
    && mkdir /artifacts && chown 10001 /artifacts

USER 10001
EXPOSE 5000
