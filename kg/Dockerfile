# The public knowledge-graph MCP server (mcp_server.py) as a container, for any host that runs one.
# It holds no secret and connects to no database: the server, its two pinned libraries, the schema,
# and the committed export for when the copy the site publishes cannot be read.
#
# Build with this folder as the context, from the repository root:
#
#     docker build -t bbqs-kg-mcp kg
#     docker run --rm -p 8000:8000 bbqs-kg-mcp        # then http://localhost:8000/health
#
# kg/README.md ("On a public URL") says how to put it on its name and list it in the MCP registry.
FROM python:3.13-slim

ENV PYTHONDONTWRITEBYTECODE=1 PYTHONUNBUFFERED=1 PIP_DISABLE_PIP_VERSION_CHECK=1

WORKDIR /srv/kg
COPY requirements-mcp.txt ./
RUN pip install --no-cache-dir -r requirements-mcp.txt
COPY mcp_server.py bbqs.owl.ttl ./
COPY export/bbqs.ttl export/bbqs.ttl

# The public name it is reached by (several: comma-separated). /mcp refuses a request for any other
# Host, and one from a page on another site. A host can set this variable without a rebuild; the
# name is also the `url` in server.json and in kg/README.md, and test_mcp_server.py holds the three
# equal.
ENV BBQS_KG_ALLOWED_HOSTS=neuromcp.brain-bbqs.org

# Listens on $PORT when the host sets one, else on 8000. No SPARQL on a public URL (kg/README.md).
USER nobody
EXPOSE 8000
CMD ["python", "mcp_server.py", "--http", "--host", "0.0.0.0", "--no-sparql"]
