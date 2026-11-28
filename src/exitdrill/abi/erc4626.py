"""Minimal read-only ERC-4626 ABI for vault state inspection."""

from exitdrill.abi.erc20 import ERC20_ABI

ERC4626_ABI = [
    *ERC20_ABI,
    {
        "type": "function",
        "name": "asset",
        "inputs": [],
        "outputs": [{"name": "", "type": "address"}],
        "stateMutability": "view",
    },
    {
        "type": "function",
        "name": "totalAssets",
        "inputs": [],
        "outputs": [{"name": "", "type": "uint256"}],
        "stateMutability": "view",
    },
    {
        "type": "function",
        "name": "convertToShares",
        "inputs": [{"name": "assets", "type": "uint256"}],
        "outputs": [{"name": "shares", "type": "uint256"}],
        "stateMutability": "view",
    },
    {
        "type": "function",
        "name": "convertToAssets",
        "inputs": [{"name": "shares", "type": "uint256"}],
        "outputs": [{"name": "assets", "type": "uint256"}],
        "stateMutability": "view",
    },
    {
        "type": "function",
        "name": "maxDeposit",
        "inputs": [{"name": "receiver", "type": "address"}],
        "outputs": [{"name": "assets", "type": "uint256"}],
        "stateMutability": "view",
    },
    {
        "type": "function",
        "name": "maxMint",
        "inputs": [{"name": "receiver", "type": "address"}],
        "outputs": [{"name": "shares", "type": "uint256"}],
        "stateMutability": "view",
    },
    {
        "type": "function",
        "name": "maxWithdraw",
        "inputs": [{"name": "owner", "type": "address"}],
        "outputs": [{"name": "assets", "type": "uint256"}],
        "stateMutability": "view",
    },
    {
        "type": "function",
        "name": "maxRedeem",
        "inputs": [{"name": "owner", "type": "address"}],
        "outputs": [{"name": "shares", "type": "uint256"}],
        "stateMutability": "view",
    },
    {
        "type": "function",
        "name": "previewDeposit",
        "inputs": [{"name": "assets", "type": "uint256"}],
        "outputs": [{"name": "shares", "type": "uint256"}],
        "stateMutability": "view",
    },
    {
        "type": "function",
        "name": "previewMint",
        "inputs": [{"name": "shares", "type": "uint256"}],
        "outputs": [{"name": "assets", "type": "uint256"}],
        "stateMutability": "view",
    },
    {
        "type": "function",
        "name": "previewWithdraw",
        "inputs": [{"name": "assets", "type": "uint256"}],
        "outputs": [{"name": "shares", "type": "uint256"}],
        "stateMutability": "view",
    },
    {
        "type": "function",
        "name": "previewRedeem",
        "inputs": [{"name": "shares", "type": "uint256"}],
        "outputs": [{"name": "assets", "type": "uint256"}],
        "stateMutability": "view",
    },
]
