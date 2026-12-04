import uvicorn


if __name__ == "__main__":
    uvicorn.run(
        "presentation_api.app:create_app", factory=True,
        host="127.0.0.1", port=8100, proxy_headers=False,
    )
