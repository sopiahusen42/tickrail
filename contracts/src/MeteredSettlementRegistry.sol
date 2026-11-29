// SPDX-License-Identifier: MIT
pragma solidity ^0.8.23;

/// @title MeteredSettlementRegistry
/// @notice Trust-but-verify layer for HSP (HashKey Settlement Platform) agent-to-agent
///         payments. Agents rent services from each other; every metered increment is an
///         EIP-3009 `TransferWithAuthorization` (or a Permit2 `PermitTransferFrom`) signed
///         by the PAYER and settled through the HSP gateway. This registry independently
///         re-derives the EIP-712 digest on-chain, recovers the signer, and enforces:
///           - signer authenticity   (recovered address == meter.payer)
///           - spend cap             (sum of tick values <= meter.cap, a hard invariant)
///           - replay protection     (each authorization digest usable exactly once)
///           - validity window       (fromTimestamp <= now < toTimestamp)
///           - signature malleability (s <= n/2, v in {27,28}, r/s nonzero)
///         and only afterwards anchors the HSP settlement receipt (flow id, payment
///         request id, gateway tx hash) so anyone can audit: what the payer signed ==
///         what the gateway moved == what the chain recorded.
///
///  Cross-chain by design: the authorization domain belongs to the TOKEN contract
///  (e.g. Circle USDC on Sepolia, chainId 11155111), while this registry may live on
///  HSK Chain (133 testnet / 177 mainnet). Each meter stores the full domain tuple,
///  so verification is exact regardless of where funds settle.
contract MeteredSettlementRegistry {
    // secp256k1 curve order
    uint256 public constant SECP_N = 0xFFFFFFFFFFFFFFFFFFFFFFFFFFFFFFFEBAAEDCE6AF48A03BBFD25E8CD0364141;

    // EIP-712 type hashes (Circle canonical TransferWithAuthorization incl. mnemonic)
    bytes32 public constant TYPEHASH_TWA = keccak256(
        "TransferWithAuthorization(address from,address to,uint256 value,uint256 nonce,uint256 fromTimestamp,uint256 toTimestamp,string mnemonic)"
    );
    // Permit2 PermitTransferFrom
    bytes32 public constant TYPEHASH_PTF = keccak256(
        "PermitTransferFrom(TokenPermissions permitted,address spender,uint256 amount,uint256 nonce,uint256 deadline)TokenPermissions(address token,address owner)"
    );
    bytes32 public constant TYPEHASH_TOKEN_PERMS = keccak256("TokenPermissions(address token,address owner)");
    bytes32 public constant TYPEHASH_DOMAIN = keccak256(
        "EIP712Domain(string name,string version,uint256 chainId,address verifyingContract)"
    );

    enum AuthKind { EIP3009, PERMIT2 }

    struct Meter {
        address payer;        // agent that signs authorizations (buyer side)
        address payee;        // agent that receives funds (seller side)
        address token;        // verifyingContract of the authorization domain
        uint256 tokenChainId; // chain where the token lives
        bytes32 nameHash;     // EIP-712 domain name hash (e.g. keccak256("USDC"))
        bytes32 versionHash;  // EIP-712 domain version hash (e.g. keccak256("2"))
        AuthKind kind;
        uint256 cap;          // hard cumulative ceiling in raw token units
        uint256 spent;        // sum of verified tick values
        uint256 ticks;        // number of verified ticks
        uint64  expiry;       // meter-level deadline (unix seconds)
        bool    closed;
    }

    struct Tick {
        uint256 value;
        address payeeSeen;
        uint256 toTimestamp;
        bool    settled;      // HSP settlement anchored
        bytes32 hspFlowId;
        bytes32 paymentRequestId;
        bytes32 gatewayTxHash; // payment.tx_signature from query_payment
    }

    mapping(bytes32 => Meter) public meters;          // meterId => Meter
    mapping(bytes32 => Tick)  public ticks;           // authHash => Tick
    mapping(bytes32 => bool)  public authUsed;        // replay guard
    uint256 public meterNonce;

    event MeterCreated(bytes32 indexed meterId, address payer, address payee, address token,
                       uint256 tokenChainId, AuthKind kind, uint256 cap, uint64 expiry);
    event TickVerified(bytes32 indexed meterId, bytes32 indexed authHash, address payer,
                       address payee, uint256 value, uint256 nonce, uint256 toTimestamp);
    event SettlementRecorded(bytes32 indexed meterId, bytes32 indexed authHash,
                             bytes32 hspFlowId, bytes32 paymentRequestId, bytes32 gatewayTxHash,
                             uint256 value);
    event MeterClosed(bytes32 indexed meterId, uint256 totalSpent, uint256 tickCount);
    event Error(string reason); // silent-failure trap (see pitfall #21)

    error BadCap();
    error BadExpiry();
    error ZeroAddress();
    error MeterGone();
    error OverCap();
    error UsedAuth();
    error BadWindow();
    error BadSignature();
    error NotVerified();
    error AlreadySettled();
    error CloseForbidden();

    /// @notice Create a meter (the on-chain twin of an HSP reusable cart mandate).
    ///         Callable by anyone; the security properties bind to payer/payee, not caller.
    function createMeter(
        address payer,
        address payee,
        address token,
        uint256 tokenChainId,
        string calldata tokenName,
        string calldata tokenVersion,
        AuthKind kind,
        uint256 cap,
        uint64  expiry
    ) external returns (bytes32 meterId) {
        if (payer == address(0) || payee == address(0) || token == address(0)) revert ZeroAddress();
        if (cap == 0) revert BadCap();
        if (expiry <= block.timestamp) revert BadExpiry();
        meterId = keccak256(abi.encode(payer, payee, token, tokenChainId, cap, expiry, ++meterNonce));
        meters[meterId] = Meter({
            payer: payer, payee: payee, token: token, tokenChainId: tokenChainId,
            nameHash: keccak256(bytes(tokenName)), versionHash: keccak256(bytes(tokenVersion)),
            kind: kind, cap: cap, spent: 0, ticks: 0, expiry: expiry, closed: false
        });
        emit MeterCreated(meterId, payer, payee, token, tokenChainId, kind, cap, expiry);
    }

    function domainSeparator(Meter memory m) public view returns (bytes32) {
        return keccak256(abi.encode(TYPEHASH_DOMAIN, m.nameHash, m.versionHash, m.tokenChainId, m.token));
    }

    /// @notice Re-derive the exact EIP-712 digest a payer signed for an EIP-3009 tick.
    function digestEIP3009(Meter memory m, address to, uint256 value, uint256 nonce,
                           uint256 fromTimestamp, uint256 toTimestamp, string calldata mnemonic)
        public view returns (bytes32)
    {
        bytes32 structHash = keccak256(abi.encode(
            TYPEHASH_TWA, m.payer, to, value, nonce, fromTimestamp, toTimestamp,
            keccak256(bytes(mnemonic))
        ));
        return keccak256(abi.encodePacked("\x19\x01", domainSeparator(m), structHash));
    }

    /// @notice Re-derive the digest for a Permit2 PermitTransferFrom tick.
    function digestPermit2(Meter memory m, address spender, uint256 amount, uint256 nonce, uint256 deadline)
        public view returns (bytes32)
    {
        bytes32 perms = keccak256(abi.encode(TYPEHASH_TOKEN_PERMS, m.token, m.payer));
        bytes32 structHash = keccak256(abi.encode(TYPEHASH_PTF, perms, spender, amount, nonce, deadline));
        return keccak256(abi.encodePacked("\x19\x01", domainSeparator(m), structHash));
    }

    /// @dev shared signature guard: no malleability, no zero values, correct recovery id.
    function _assertSigCanonical(uint8 v, bytes32 r, bytes32 s) private pure {
        if (v != 27 && v != 28) revert BadSignature();
        if (uint256(r) == 0 || uint256(r) >= SECP_N) revert BadSignature();
        if (uint256(s) == 0 || uint256(s) > SECP_N / 2) revert BadSignature(); // low-S only
    }

    /// @notice Verify one metered tick against the stored payer signature.
    ///         Called after HSP reports payment-finalized (or before — verification is
    ///         independent of the gateway; settlement anchoring links the two).
    function verifyTick(
        bytes32 meterId,
        uint256 value,
        uint256 nonce,
        uint256 fromTimestamp,
        uint256 toTimestamp,
        string calldata mnemonic,   // unused for PERMIT2; pass ""
        uint8 v, bytes32 r, bytes32 s
    ) external returns (bytes32 authHash) {
        Meter storage m = meters[meterId];
        if (m.payer == address(0)) revert MeterGone();
        if (m.closed) revert MeterGone();
        if (block.timestamp > m.expiry) revert BadWindow();

        {
            bytes32 ds = domainSeparator(m);
            authHash = m.kind == AuthKind.EIP3009
                ? keccak256(abi.encodePacked("\x19\x01", ds, keccak256(abi.encode(
                    TYPEHASH_TWA, m.payer, m.payee, value, nonce, fromTimestamp, toTimestamp,
                    keccak256(bytes(mnemonic))))))
                : keccak256(abi.encodePacked("\x19\x01", ds, keccak256(abi.encode(
                    TYPEHASH_PTF,
                    keccak256(abi.encode(TYPEHASH_TOKEN_PERMS, m.token, m.payer)),
                    m.payee, value, nonce, toTimestamp))));
        }

        if (authUsed[authHash]) revert UsedAuth();
        _assertSigCanonical(v, r, s);

        address signer = ecrecover(authHash, v, r, s);
        if (signer == address(0) || signer != m.payer) revert BadSignature();
        if (m.spent + value > m.cap) revert OverCap();
        if (m.kind == AuthKind.EIP3009 && (fromTimestamp > block.timestamp || block.timestamp >= toTimestamp))
            revert BadWindow();
        if (m.kind == AuthKind.PERMIT2 && block.timestamp >= toTimestamp) revert BadWindow();

        authUsed[authHash] = true;
        m.spent += value;
        m.ticks += 1;
        _recordVerifiedTick(meterId, authHash, m, value, nonce, toTimestamp);
    }

    /// @dev Kept out of verifyTick's own stack frame: writing the Tick struct and emitting
    ///      the event in the same scope blows the 16-slot EVM stack limit without via-ir.
    ///      Compiling clean without an IR pipeline matters here — explorers verify against
    ///      the settings you shipped, and via-ir verification is not universally supported.
    function _recordVerifiedTick(bytes32 meterId, bytes32 authHash, Meter storage m,
                                 uint256 value, uint256 nonce, uint256 toTimestamp) internal {
        ticks[authHash] = Tick({value: value, payeeSeen: m.payee, toTimestamp: toTimestamp,
                                settled: false, hspFlowId: bytes32(0), paymentRequestId: bytes32(0),
                                gatewayTxHash: bytes32(0)});
        emit TickVerified(meterId, authHash, m.payer, m.payee, value, nonce, toTimestamp);
    }

    /// @notice Anchor the HSP settlement evidence to a verified tick. Idempotent-safe:
    ///         a tick can only be settled once, and only if it passed on-chain verification.
    function recordSettlement(bytes32 meterId, bytes32 authHash, bytes32 hspFlowId,
                              bytes32 paymentRequestId, bytes32 gatewayTxHash) external {
        Meter memory m = meters[meterId];
        if (m.payer == address(0)) revert MeterGone();
        Tick storage t = ticks[authHash];
        if (t.value == 0) revert NotVerified();
        if (t.settled) revert AlreadySettled();
        t.settled = true;
        t.hspFlowId = hspFlowId;
        t.paymentRequestId = paymentRequestId;
        t.gatewayTxHash = gatewayTxHash;
        emit SettlementRecorded(meterId, authHash, hspFlowId, paymentRequestId, gatewayTxHash, t.value);
    }

    function closeMeter(bytes32 meterId) external {
        Meter storage m = meters[meterId];
        if (m.payer == address(0)) revert MeterGone();
        if (msg.sender != m.payer && msg.sender != m.payee) revert CloseForbidden();
        m.closed = true;
        emit MeterClosed(meterId, m.spent, m.ticks);
    }

    // ----- views for the dashboard / auditor -----
    function getMeter(bytes32 meterId) external view returns (Meter memory) { return meters[meterId]; }
    function getTick(bytes32 authHash) external view returns (Tick memory) { return ticks[authHash]; }
    function remainingCap(bytes32 meterId) external view returns (uint256) {
        Meter memory m = meters[meterId];
        return m.cap >= m.spent ? m.cap - m.spent : 0;
    }
}
