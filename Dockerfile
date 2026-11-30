# Query engine image: serves one privacy model over HTTP (default) or MCP.
#   docker build -t opp-engine .
#   docker run --rm -p 8765:8765 -v $PWD/acme.opp.yaml:/model.opp.yaml -e OPP_TOKEN=... opp-engine
FROM python:3.12-slim
WORKDIR /app
RUN apt-get update && apt-get install -y --no-install-recommends git && rm -rf /var/lib/apt/lists/*
COPY pyproject.toml README.md LICENSE ./
COPY src ./src
RUN pip install --no-cache-dir ".[server,mcp,documents]"
RUN useradd --uid 10001 opp
USER opp
EXPOSE 8765
ENTRYPOINT ["opp-engine", "serve", "/model.opp.yaml"]
CMD ["--http", "0.0.0.0:8765"]
