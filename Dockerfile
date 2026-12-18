FROM python:3.13-slim
WORKDIR /app
COPY pyproject.toml README.md ./
COPY src ./src
COPY data ./data
RUN pip install --no-cache-dir .
ENV PYTHONUNBUFFERED=1
# Default: MCP server over stdio. Override, e.g.
#   docker run --rm server-bmc-diag-agent bmcdiag check --url http://host:8000
CMD ["bmcdiag-mcp"]
