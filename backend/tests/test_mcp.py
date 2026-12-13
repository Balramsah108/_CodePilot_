import asyncio

from backend.app.mcp_client import repository_tools


def test_mcp_tools(repo):
    async def run():
        async with repository_tools(repo.root) as (session, definitions):
            assert {item["function"]["name"] for item in definitions} == {
                "list_files", "read_file", "search_code", "get_git_diff",
            }
            reply = await session.call_tool("read_file", {"path": "maths.py"})
            assert not reply.isError and "return a - b" in reply.content[0].text
            assert (await session.call_tool("read_file", {"path": "../maths.py"})).isError

    asyncio.run(run())
