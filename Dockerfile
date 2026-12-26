FROM python:3.13-slim
ENV PYTHONDONTWRITEBYTECODE=1 PYTHONUNBUFFERED=1
WORKDIR /opt/dpdp-shield
COPY pyproject.toml README.md ./
COPY src ./src
RUN pip install --no-cache-dir '.[server]'
COPY deploy/check_isolation.py /opt/dpdp-shield/check_isolation.py
USER 65532:65532
EXPOSE 8080
ENTRYPOINT ["dpdp-shield-serve", "--host", "0.0.0.0"]
