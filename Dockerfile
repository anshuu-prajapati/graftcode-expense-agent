# Runs the expense-service module on Graftcode Gateway.
# Pattern from https://academy.graftcode.com/quick-start/expose-mcp/python
FROM python:3.13-bookworm

RUN apt-get update && apt-get install -y --no-install-recommends curl ca-certificates \
    && rm -rf /var/lib/apt/lists/*

WORKDIR /app
RUN curl -fsSL grft.dev/get/gg | sh && dpkg -i gg.deb && rm gg.deb

COPY services/expense-service/ ./expense-service/

ENV EXPENSE_DB_PATH=/data/expenses.db
VOLUME ["/data"]

EXPOSE 80
# GC_PROJECT_KEY is supplied at runtime (docker run --env-file .env), never baked in.
CMD ["gg", "--modules", "./expense-service/", "--runtime", "python"]
