import asyncio
import sys
sys.path.insert(0, '/home/xiag/real-estate-os/backend')
sys.path.insert(0, '/home/xiag/real-estate-os')

from httpx import AsyncClient, ASGITransport

async def main():
    from backend.main import app
    transport = ASGITransport(app=app)
    async with AsyncClient(transport=transport, base_url='http://test') as client:
        # Login
        login_resp = await client.post('/api/v1/auth/login', json={'email': 'test@example.com', 'password': 'password123'})
        print('LOGIN:', login_resp.status_code)
        token = login_resp.json().get('token')
        print('Token present:', bool(token))
        
        # List deals
        resp = await client.get('/api/v1/deals', headers={'Authorization': f'Bearer {token}'})
        print('DEALS STATUS:', resp.status_code)
        print('DEALS BODY:', resp.text[:2000])

asyncio.run(main())
