import os

import uvicorn

if __name__ == "__main__":
    uvicorn.run(
        "server.main:app",
        host=os.getenv("HOST", "127.0.0.1"),
        port=int(os.getenv("PORT", "8000")),
        ws="websockets-sansio",
        ws_max_size=32768,
        ws_per_message_deflate=False,
    )
