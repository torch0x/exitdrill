"""Minimal Yearn V3 (v3.0.4) ABI for vault state inspection.

Source:
https://github.com/yearn/yearn-vaults-v3/blob/v3.0.4/contracts/VaultV3.vy
"""

from exitdrill.abi.erc4626 import ERC4626_ABI

YEARN_V3_VAULT_ABI = [
    *ERC4626_ABI,
    {
        "type": "function",
        "name": "apiVersion",
        "inputs": [],
        "outputs": [{"name": "", "type": "string"}],
        "stateMutability": "pure",
    },
    {
        "type": "function",
        "name": "totalIdle",
        "inputs": [],
        "outputs": [{"name": "", "type": "uint256"}],
        "stateMutability": "view",
    },
    {
        "type": "function",
        "name": "totalDebt",
        "inputs": [],
        "outputs": [{"name": "", "type": "uint256"}],
        "stateMutability": "view",
    },
    {
        "type": "function",
        "name": "get_default_queue",
        "inputs": [],
        "outputs": [{"name": "", "type": "address[]"}],
        "stateMutability": "view",
    },
    {
        "type": "function",
        "name": "use_default_queue",
        "inputs": [],
        "outputs": [{"name": "", "type": "bool"}],
        "stateMutability": "view",
    },
    {
        "type": "function",
        "name": "strategies",
        "inputs": [{"name": "", "type": "address"}],
        "outputs": [
            {
                "name": "",
                "type": "tuple",
                "components": [
                    {"name": "activation", "type": "uint256"},
                    {"name": "last_report", "type": "uint256"},
                    {"name": "current_debt", "type": "uint256"},
                    {"name": "max_debt", "type": "uint256"},
                ],
            }
        ],
        "stateMutability": "view",
    },
]
