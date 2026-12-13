import argparse
from pathlib import Path
from typing import Annotated

from mcp.server.fastmcp import FastMCP
from pydantic import Field

from .repository import Repository


def make_server(repo: Repository) -> FastMCP:
    server = FastMCP("CodePilot repository")

    @server.tool()
    def list_files(prefix: Annotated[str, Field(max_length=260)] = "",
                   limit: Annotated[int, Field(ge=1, le=200)] = 120) -> list[str]:
        """List tracked source and text paths, optionally under a directory prefix."""
        return repo.list_files(prefix, limit)

    @server.tool()
    def read_file(path: Annotated[str, Field(min_length=1, max_length=260)],
                  start: Annotated[int, Field(ge=1)] = 1,
                  end: Annotated[int, Field(ge=1)] = 200) -> str:
        """Read a range of at most 200 lines from a repository text file."""
        return repo.read_file(path, start, end)

    @server.tool()
    def search_code(query: Annotated[str, Field(min_length=1, max_length=160)],
                    limit: Annotated[int, Field(ge=1, le=30)] = 20) -> list[dict]:
        """Search tracked text files for a literal string and return matching lines."""
        return repo.search_code(query, limit)

    @server.tool()
    def get_git_diff() -> str:
        """Read the current changes against the original checkout."""
        return repo.get_git_diff()[:20_000]

    return server


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description="Serve scoped CodePilot repository tools over stdio.")
    parser.add_argument("workspace", type=Path)
    args = parser.parse_args()
    make_server(Repository(args.workspace)).run(transport="stdio")
