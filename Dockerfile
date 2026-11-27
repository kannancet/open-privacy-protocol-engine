# Query engine image: serves one privacy model over HTTP (default) or MCP.
#   docker build -t privet-kit .
#   docker run --rm -p 8765:8765 -v $PWD/acme.privet.yaml:/model.privet.yaml -e PRIVET_TOKEN=... privet-kit
FROM python:3.12-slim
WORKDIR /app
RUN apt-get update && apt-get install -y --no-install-recommends git && rm -rf /var/lib/apt/lists/*
COPY pyproject.toml README.md LICENSE ./
COPY src ./src
RUN pip install --no-cache-dir ".[server,mcp,documents]"
RUN useradd --uid 10001 privet
USER privet
EXPOSE 8765
ENTRYPOINT ["privet-kit", "serve", "/model.privet.yaml"]
CMD ["--http", "0.0.0.0:8765"]
