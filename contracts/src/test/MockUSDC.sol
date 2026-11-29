// SPDX-License-Identifier: MIT
pragma solidity ^0.8.23;

/// @notice Minimal Circle-USDC stand-in: EIP-3009 transferWithAuthorization with the
///         exact canonical digest + AuthorizationUsed event, so the mock HSP gateway can
///         execute payer-signed ticks locally and the auditor can cross-check events.
contract MockUSDC {
    string public name = "USDC";
    string public version = "2";
    uint8 public decimals = 6;

    // In production the token lives on chain X (e.g. Sepolia 11155111) while the
    // registry audits from another chain. For E2E we pin the domain chain id so the
    // simulated token can honor cross-chain authorization domains.
    uint256 public immutable domainChainId;

    constructor(uint256 domainChainId_) { domainChainId = domainChainId_; }

    mapping(address => uint256) public balanceOf;
    mapping(bytes32 => bool) public authorizationUsed;

    event Transfer(address indexed from, address indexed to, uint256 value);
    event AuthorizationUsed(address indexed authorizer, bytes32 indexed nonce, uint256 amount);

    bytes32 private constant TYPEHASH_TWA = keccak256(
        "TransferWithAuthorization(address from,address to,uint256 value,uint256 nonce,uint256 fromTimestamp,uint256 toTimestamp,string mnemonic)");
    bytes32 private constant TYPEHASH_DOMAIN = keccak256(
        "EIP712Domain(string name,string version,uint256 chainId,address verifyingContract)");

    function mint(address to, uint256 v) external {
        balanceOf[to] += v;
        emit Transfer(address(0), to, v);
    }

    function domainSeparator() public view returns (bytes32) {
        return keccak256(abi.encode(TYPEHASH_DOMAIN, keccak256(bytes(name)),
                keccak256(bytes(version)), domainChainId, address(this)));
    }

    function digest(address from, address to, uint256 value, uint256 nonce,
                    uint256 fromTimestamp, uint256 toTimestamp, string calldata mnemonic)
        public view returns (bytes32)
    {
        bytes32 structHash = keccak256(abi.encode(TYPEHASH_TWA, from, to, value, nonce,
                fromTimestamp, toTimestamp, keccak256(bytes(mnemonic))));
        return keccak256(abi.encodePacked("\x19\x01", domainSeparator(), structHash));
    }

    /// @notice the gateway-relayed execution path (what HSP's broadcaster does)
    function transferWithAuthorization(address from, address to, uint256 value, uint256 nonce,
        uint256 fromTimestamp, uint256 toTimestamp, string calldata mnemonic,
        uint8 v, bytes32 r, bytes32 s) external {
        require(block.timestamp >= fromTimestamp && block.timestamp < toTimestamp, "window");
        bytes32 d = digest(from, to, value, nonce, fromTimestamp, toTimestamp, mnemonic);
        require(ecrecover(d, v, r, s) == from, "signer");
        bytes32 n = bytes32(nonce);
        require(!authorizationUsed[n], "used");
        authorizationUsed[n] = true;
        require(balanceOf[from] >= value, "balance");
        balanceOf[from] -= value;
        balanceOf[to] += value;
        emit AuthorizationUsed(from, n, value);
        emit Transfer(from, to, value);
    }
}
