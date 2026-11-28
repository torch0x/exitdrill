from web3 import AsyncHTTPProvider, AsyncWeb3


async def create_rpc_client(rpc_url: str) -> AsyncWeb3:
    """Create and validate an asynchronous Ethereum mainnet RPC client. The caller is responsible for disconnecting the provider."""
    w3 = AsyncWeb3(AsyncHTTPProvider(rpc_url, request_kwargs={"timeout": 10}))

    try:
        if not await w3.is_connected():
            raise ConnectionError("RPC is not available.")

        chain_id = await w3.eth.chain_id
        if chain_id != 1:
            raise ValueError(
                f"Expected Ethereum Mainnet (chain ID = 1), got chain ID {chain_id}."
            )

    except BaseException:
        await w3.provider.disconnect()
        raise

    return w3
