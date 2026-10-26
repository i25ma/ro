import XCTest
import RoCoreHost

/// SHA-256 的标准测试向量（FIPS 180-4）。
///
/// `plan.bin` 的静态段校验依赖它（`spec/plan-layout.md` §2.1 规则 2），
/// 所以它必须有 **独立于实现** 的已知答案。
final class Sha256Tests: XCTestCase {

    func testStandardVectors() {
        XCTAssertEqual(
            Sha256.hexDigest(Array("".utf8)),
            "e3b0c44298fc1c149afbf4c8996fb92427ae41e4649b934ca495991b7852b855"
        )
        XCTAssertEqual(
            Sha256.hexDigest(Array("abc".utf8)),
            "ba7816bf8f01cfea414140de5dae2223b00361a396177a9cb410ff61f20015ad"
        )
        XCTAssertEqual(
            Sha256.hexDigest(Array("abcdbcdecdefdefgefghfghighijhijkijkljklmklmnlmnomnopnopq".utf8)),
            "248d6a61d20638b8e5c026930c3e6039a33ce45964ff2167f6ecedd419db06c1"
        )
    }

    func testBlockBoundaryVectors() {
        // 55 / 56 / 64 字节 —— 覆盖填充的三种边界。
        XCTAssertEqual(
            Sha256.hexDigest(Array(repeating: UInt8(ascii: "a"), count: 55)),
            "9f4390f8d30c2dd92ec9f095b65e2b9ae9b0a925a5258e241c9f1e910f734318"
        )
        XCTAssertEqual(
            Sha256.hexDigest(Array(repeating: UInt8(ascii: "a"), count: 56)),
            "b35439a4ac6f0948b6d6f9e3c6af0f5f590ce20f1bde7090ef7970686ec6738a"
        )
        XCTAssertEqual(
            Sha256.hexDigest(Array(repeating: UInt8(ascii: "a"), count: 64)),
            "ffe054fe7ae0cb6dc65c3af9b61d5209f439851db43d0ba5997337df154668eb"
        )
    }

    func testDigestLength() {
        XCTAssertEqual(Sha256.hash(Array("x".utf8)).count, 32)
        XCTAssertEqual(Sha256.hexDigest(Array("x".utf8)).count, 64)
    }
}
