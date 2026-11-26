import asyncio

from json import dumps, loads
from uuid import uuid4

from fastmcp import FastMCP

from backend.database import async_session_factory
from backend.infrastructure.knowledge_persistence.postgresql_knowledge_revision_repository import PostgreSQLKnowledgeRevisionRepository, _knowledge_revisions

async def get_knowledge_revision_impl(revision_id):
    async with async_session_factory() as session:
        repo = PostgreSQLKnowledgeRevisionRepository(session=session)
        record = await repo.get_by_id(revision_id)
        if record is None:
            return None
        
        return {
            'revision_id': record.revision_id,
            'revision_number': record.revision_number,
            'source_document_id': record.source_document_id,
            'created_at': record.created_at.isoformat() if record.created_at else None,
            'metadata': dict(record.metadata or {}),
        }

mcp = FastMCP(name='RealEstateOS-for-test')

@mcp.tool
async def knowledge_revision_tool(revision_id):
    return await get_knowledge_revision_impl(revision_id)

async def test():
    print('Tools registered:', await mcp.list_tools())
    
    unique_id = f'mcp-protocol-test-{uuid4().hex[:8]}'
    
    from sqlalchemy import insert
    
    async with async_session_factory() as session:
        await session.execute(insert(_knowledge_revisions).values(
            revision_id=unique_id,
            revision_number=1,
            source_document_id='mcp-protocol-test',
            created_at=asyncio.get_event_loop().time(),
            metadata=dumps({'project': 'mcp', 'test': 'protocol-verification'})
        ))
        await session.commit()
    
    result = await mcp.call_tool('knowledge_revision_tool', {'revision_id': unique_id})
    print(f'call_tool result type: {type(result)}')
    print(f'call_tool result: {result}')
    if hasattr(result, 'data'):
        print(f'call_tool result.data: {result.data}')
    if hasattr(result, 'content'):
        print(f'call_tool result.content: {result.content}')
    if hasattr(result, 'text'):
        print(f'call_tool result.text: {result.text}')
    
    from sqlalchemy import text
    async with async_session_factory() as session:
        await session.execute(text('DELETE FROM knowledge_revisions WHERE revision_id = :uid'), {'uid': unique_id})
        await session.commit()
    
    result2 = await mcp.call_tool('knowledge_revision_tool', {'revision_id': 'no-such-rev-' + uuid4().hex[:4]})
    print(f'\nNot-found call_tool result: {result2}')

asyncio.run(test())