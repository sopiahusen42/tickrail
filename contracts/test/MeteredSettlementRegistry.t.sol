// SPDX-License-Identifier: MIT
pragma solidity ^0.8.23;

import {Test} from "forge-std/Test.sol";
import {MeteredSettlementRegistry as R} from "../src/MeteredSettlementRegistry.sol";

contract MeteredSettlementRegistryTest is Test {
    R public reg;
    address payer;
    address payee = makeAddr("sellerAgent");
    address token = 0x1c7D4B196Cb0C7B01d743Fbc6116a902379C7238; // Circle USDC Sepolia
    uint256 tokenChainId = 11155111;                            // Sepolia, NOT this chain
    uint256 CAP = 1_000_000;                                    // 1.00 USDC raw (6 dp)
    bytes32 meterId;

    // payer signing key for tests
    uint256 PAYER_PK = 0xA11CE;

    function setUp() public {
        payer = vm.addr(PAYER_PK);
        vm.warp(1_700_000_000); // realistic mainnet-ish time; avoid underflow in window tests
        reg = new R();
        vm.chainId(133); // registry lives on HSK testnet
        meterId = reg.createMeter(payer, payee, token, tokenChainId, "USDC", "2",
                                  R.AuthKind.EIP3009, CAP, uint64(block.timestamp + 30 days));
    }

    function _domain() internal view returns (bytes32) { return reg.domainSeparator(reg.getMeter(meterId)); }

    function _digest(address to, uint256 value, uint256 nonce, uint256 fts, uint256 tts, string memory mn)
        internal view returns (bytes32)
    {
        return reg.digestEIP3009(reg.getMeter(meterId), to, value, nonce, fts, tts, mn);
    }

    function _sign(bytes32 d, uint256 pk) internal view returns (uint8 v, bytes32 r, bytes32 s) {
        (v, r, s) = vm.sign(pk, d);
    }

    // ---------- happy path ----------
    function test_tick_verifies_and_accumulates() public {
        uint256 value = 250_000; uint256 nonce = 1;
        uint256 fts = block.timestamp - 10; uint256 tts = block.timestamp + 300;
        bytes32 d = _digest(payee, value, nonce, fts, tts, "");
        (uint8 v, bytes32 r, bytes32 s) = _sign(d, PAYER_PK);
        bytes32 ah = reg.verifyTick(meterId, value, nonce, fts, tts, "", v, r, s);
        R.Meter memory m = reg.getMeter(meterId);
        assertEq(m.spent, value); assertEq(m.ticks, 1);
        assertEq(reg.remainingCap(meterId), CAP - value);
        assertTrue(reg.authUsed(ah));
        // second tick, new nonce — expectEmit guards THIS emit
        (v, r, s) = _sign(_digest(payee, 100_000, 2, fts, tts, ""), PAYER_PK);
        vm.expectEmit(true, true, false, true);
        emit R.TickVerified(meterId, _digest(payee, 100_000, 2, fts, tts, ""), payer, payee, 100_000, 2, tts);
        reg.verifyTick(meterId, 100_000, 2, fts, tts, "", v, r, s);
        assertEq(reg.getMeter(meterId).spent, value + 100_000);
    }

    // ---------- signer authenticity ----------
    function test_fails_wrong_signer() public {
        uint256 fts = block.timestamp - 1; uint256 tts = block.timestamp + 300;
        bytes32 d = _digest(payee, 1000, 1, fts, tts, "");
        (uint8 v, bytes32 r, bytes32 s) = _sign(d, 0xBEEF); // not the payer
        vm.expectRevert(R.BadSignature.selector);
        reg.verifyTick(meterId, 1000, 1, fts, tts, "", v, r, s);
    }

    function test_fails_payee_spoof() public {
        // attacker redirects funds to themselves under a valid-looking payer sig
        uint256 fts = block.timestamp - 1; uint256 tts = block.timestamp + 300;
        address attacker = makeAddr("attacker");
        bytes32 d = _digest(attacker, 1000, 1, fts, tts, "");
        (uint8 v, bytes32 r, bytes32 s) = _sign(d, PAYER_PK);
        // verifyTick binds `to` to meter.payee, so this digest will not match -> BadSignature
        vm.expectRevert(R.BadSignature.selector);
        reg.verifyTick(meterId, 1000, 1, fts, tts, "", v, r, s);
    }

    // ---------- cap invariant ----------
    function test_fails_over_cap() public {
        uint256 fts = block.timestamp - 1; uint256 tts = block.timestamp + 300;
        bytes32 d = _digest(payee, CAP + 1, 1, fts, tts, "");
        (uint8 v, bytes32 r, bytes32 s) = _sign(d, PAYER_PK);
        vm.expectRevert(R.OverCap.selector);
        reg.verifyTick(meterId, CAP + 1, 1, fts, tts, "", v, r, s);
    }

    function test_fails_cumulative_over_cap() public {
        uint256 fts = block.timestamp - 1; uint256 tts = block.timestamp + 300;
        uint256 half = CAP / 2 + 1;
        for (uint256 i = 1; i <= 2; i++) {
            bytes32 d = _digest(payee, half, i, fts, tts, "");
            (uint8 v, bytes32 r, bytes32 s) = _sign(d, PAYER_PK);
            if (i == 2) vm.expectRevert(R.OverCap.selector);
            reg.verifyTick(meterId, half, i, fts, tts, "", v, r, s);
        }
    }

    // ---------- replay ----------
    function test_fails_replay() public {
        uint256 fts = block.timestamp - 1; uint256 tts = block.timestamp + 300;
        bytes32 d = _digest(payee, 1000, 7, fts, tts, "tick-7");
        (uint8 v, bytes32 r, bytes32 s) = _sign(d, PAYER_PK);
        reg.verifyTick(meterId, 1000, 7, fts, tts, "tick-7", v, r, s);
        vm.expectRevert(R.UsedAuth.selector);
        reg.verifyTick(meterId, 1000, 7, fts, tts, "tick-7", v, r, s);
    }

    // ---------- validity window ----------
    function test_fails_expired_window() public {
        uint256 fts = block.timestamp - 100; uint256 tts = block.timestamp - 1; // already past
        bytes32 d = _digest(payee, 1000, 1, fts, tts, "");
        (uint8 v, bytes32 r, bytes32 s) = _sign(d, PAYER_PK);
        vm.expectRevert(R.BadWindow.selector);
        reg.verifyTick(meterId, 1000, 1, fts, tts, "", v, r, s);
    }

    function test_fails_not_yet_valid_window() public {
        uint256 fts = block.timestamp + 500; uint256 tts = block.timestamp + 600;
        bytes32 d = _digest(payee, 1000, 1, fts, tts, "");
        (uint8 v, bytes32 r, bytes32 s) = _sign(d, PAYER_PK);
        vm.expectRevert(R.BadWindow.selector);
        reg.verifyTick(meterId, 1000, 1, fts, tts, "", v, r, s);
    }

    // ---------- signature malleability (the CometBFT lesson, applied) ----------
    function test_fails_high_s() public {
        uint256 fts = block.timestamp - 1; uint256 tts = block.timestamp + 300;
        bytes32 d = _digest(payee, 1000, 1, fts, tts, "");
        (uint8 v, bytes32 r, bytes32 s) = _sign(d, PAYER_PK);
        bytes32 highS = bytes32(reg.SECP_N() - uint256(s)); // s' = n - s, same pubkey recovery
        vm.expectRevert(R.BadSignature.selector);
        reg.verifyTick(meterId, 1000, 1, fts, tts, "", v, r, highS);
    }

    function test_fails_bad_v() public {
        uint256 fts = block.timestamp - 1; uint256 tts = block.timestamp + 300;
        bytes32 d = _digest(payee, 1000, 1, fts, tts, "");
        (uint8 v, bytes32 r, bytes32 s) = _sign(d, PAYER_PK);
        vm.expectRevert(R.BadSignature.selector);
        reg.verifyTick(meterId, 1000, 1, fts, tts, "", uint8(v + 2), r, s);
    }

    // ---------- settlement anchoring ----------
    function test_settlement_requires_verified_tick() public {
        vm.expectRevert(R.NotVerified.selector);
        reg.recordSettlement(meterId, keccak256("nope"), bytes32("flow"), bytes32("req"), bytes32("tx"));
    }

    function test_settlement_double_record_rejected() public {
        uint256 fts = block.timestamp - 1; uint256 tts = block.timestamp + 300;
        bytes32 d = _digest(payee, 1000, 1, fts, tts, "");
        (uint8 v, bytes32 r, bytes32 s) = _sign(d, PAYER_PK);
        bytes32 ah = reg.verifyTick(meterId, 1000, 1, fts, tts, "", v, r, s);
        reg.recordSettlement(meterId, ah, bytes32("flow-1"), bytes32("req-1"), bytes32("txhash-1"));
        R.Tick memory t = reg.getTick(ah);
        assertTrue(t.settled); assertEq(t.value, 1000);
        vm.expectRevert(R.AlreadySettled.selector);
        reg.recordSettlement(meterId, ah, bytes32("flow-2"), bytes32("req-2"), bytes32("txhash-2"));
    }

    // ---------- cross-chain domain exactness ----------
    function test_crosschain_domain_is_exact() public {
        // a signature for the SAME meter but WRONG chain must fail
        R.Meter memory m = reg.getMeter(meterId);
        bytes32 wrongDomain = keccak256(abi.encode(
            reg.TYPEHASH_DOMAIN(), m.nameHash, m.versionHash, uint256(177), m.token)); // mainnet id
        bytes32 structHash = keccak256(abi.encode(
            reg.TYPEHASH_TWA(), payer, payee, uint256(1000), uint256(1),
            block.timestamp - 1, block.timestamp + 300, keccak256("")));
        bytes32 dWrong = keccak256(abi.encodePacked("\x19\x01", wrongDomain, structHash));
        (uint8 v, bytes32 r, bytes32 s) = _sign(dWrong, PAYER_PK);
        vm.expectRevert(R.BadSignature.selector);
        reg.verifyTick(meterId, 1000, 1, block.timestamp - 1, block.timestamp + 300, "", v, r, s);
    }

    // ---------- permit2 path ----------
    function test_permit2_tick() public {
        bytes32 pm = reg.createMeter(payer, payee, token, tokenChainId, "USDC", "2",
                                     R.AuthKind.PERMIT2, CAP, uint64(block.timestamp + 30 days));
        R.Meter memory m = reg.getMeter(pm);
        bytes32 perms = keccak256(abi.encode(reg.TYPEHASH_TOKEN_PERMS(), token, payer));
        bytes32 structHash = keccak256(abi.encode(reg.TYPEHASH_PTF(), perms, payee, uint256(5000),
                                                  uint256(9), block.timestamp + 300));
        bytes32 d = keccak256(abi.encodePacked("\x19\x01", reg.domainSeparator(m), structHash));
        (uint8 v, bytes32 r, bytes32 s) = _sign(d, PAYER_PK);
        reg.verifyTick(pm, 5000, 9, 0, block.timestamp + 300, "", v, r, s);
        assertEq(reg.getMeter(pm).spent, 5000);
    }

    // ---------- meter lifecycle ----------
    function test_close_meter_permissions_and_freeze() public {
        vm.prank(makeAddr("randos"));
        vm.expectRevert(R.CloseForbidden.selector);
        reg.closeMeter(meterId);
        vm.prank(payer);
        reg.closeMeter(meterId);
        uint256 fts = block.timestamp - 1; uint256 tts = block.timestamp + 300;
        bytes32 d = _digest(payee, 1000, 1, fts, tts, "");
        (uint8 v, bytes32 r, bytes32 s) = _sign(d, PAYER_PK);
        vm.expectRevert(R.MeterGone.selector);
        reg.verifyTick(meterId, 1000, 1, fts, tts, "", v, r, s);
    }

    function test_create_meter_validation() public {
        vm.expectRevert(R.BadCap.selector);
        reg.createMeter(payer, payee, token, tokenChainId, "USDC", "2", R.AuthKind.EIP3009, 0, uint64(block.timestamp + 10));
        vm.expectRevert(R.BadExpiry.selector);
        reg.createMeter(payer, payee, token, tokenChainId, "USDC", "2", R.AuthKind.EIP3009, CAP, uint64(block.timestamp));
        vm.expectRevert(R.ZeroAddress.selector);
        reg.createMeter(address(0), payee, token, tokenChainId, "USDC", "2", R.AuthKind.EIP3009, CAP, uint64(block.timestamp + 10));
    }

    // helper on the contract side for SECP_N access in tests
}
