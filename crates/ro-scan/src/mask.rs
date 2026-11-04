//! Text masking: blank out comments and string literals **while preserving byte
//! offsets**.
//!
//! Why this exists: a text-level scanner that matches raw source text produces
//! false positives on
//!
//! ```text
//! // AppsFlyerLib.getInstance().init(...)   <- a comment
//! val hint = "call AppsFlyerLib.init() to start"   <- a string literal
//! ```
//!
//! Both would be reported as "SDK init call sites", but neither is a call.
//! Masking replaces the *content* of comments and string literals with spaces,
//! so every offset in the masked text still points at the same byte in the
//! original text. We can therefore match against the masked text and report
//! positions in the original.
//!
//! Newlines are preserved so line numbers stay correct.

/// How to treat a single quote.
#[derive(Debug, Clone, Copy, PartialEq, Eq)]
pub enum QuoteStyle {
    /// `'x'` is a character literal (Kotlin, Java, Swift).
    ///
    /// In these languages a single quote always opens a one-character literal.
    Char,
    /// `'...'` is a string literal (Groovy / Gradle DSL).
    ///
    /// Gradle build scripts use single quotes for dependency coordinates, so
    /// treating them as character literals would mask out the whole
    /// declaration.
    Str,
}

/// What gets blanked out.
#[derive(Debug, Clone, Copy, PartialEq, Eq)]
pub enum MaskMode {
    /// Blank **comments only**; string literal content is preserved.
    ///
    /// Used by the dependency scanner: a dependency coordinate *lives inside* a
    /// string literal, so blanking strings would erase the very thing we are
    /// looking for. Strings are still *tracked* so that a `//` inside a string
    /// (for example the `https://` of a SwiftPM URL) is not mistaken for the
    /// start of a comment.
    CommentsOnly,
    /// Blank **comments and string literals**.
    ///
    /// Used by the source scanner: an init call mentioned inside a string
    /// literal is not a call, and must not be reported.
    CommentsAndStrings,
}

/// Mask comments and string literals in `text`.
///
/// The returned string has the **same byte length** as `text` and the same
/// newline positions. Comment and string content is replaced by spaces.
///
/// This is a deliberately simple lexer: it handles the common cases (line
/// comments, block comments, double-quoted strings, raw triple-quoted strings,
/// single-quoted literals) and does not attempt to be a full language parser.
/// Over-masking is acceptable (it can only lose findings, never invent them);
/// under-masking is the dangerous direction, so the rules err on the side of
/// masking.
pub fn mask(text: &str, quote_style: QuoteStyle) -> String {
    mask_with(text, quote_style, MaskMode::CommentsAndStrings)
}

/// Mask with an explicit [`MaskMode`].
pub fn mask_with(text: &str, quote_style: QuoteStyle, mode: MaskMode) -> String {
    let blank_strings = mode == MaskMode::CommentsAndStrings;
    let b = text.as_bytes();
    let mut out = Vec::with_capacity(b.len());
    let mut i = 0usize;

    // States
    #[derive(PartialEq)]
    enum St {
        Code,
        LineComment,
        BlockComment,
        Str,
        RawStr,
        Char,
    }
    let mut st = St::Code;

    while i < b.len() {
        let c = b[i];
        let next = if i + 1 < b.len() { b[i + 1] } else { 0 };

        match st {
            St::Code => {
                if c == b'/' && next == b'/' {
                    st = St::LineComment;
                    out.push(b' ');
                    out.push(b' ');
                    i += 2;
                    continue;
                }
                if c == b'/' && next == b'*' {
                    st = St::BlockComment;
                    out.push(b' ');
                    out.push(b' ');
                    i += 2;
                    continue;
                }
                // Kotlin / Swift raw string: """
                if c == b'"' && next == b'"' && i + 2 < b.len() && b[i + 2] == b'"' {
                    st = St::RawStr;
                    out.extend_from_slice(b"   ");
                    i += 3;
                    continue;
                }
                if c == b'"' {
                    st = St::Str;
                    out.push(b' ');
                    i += 1;
                    continue;
                }
                if c == b'\'' {
                    st = match quote_style {
                        QuoteStyle::Char => St::Char,
                        QuoteStyle::Str => St::Str,
                    };
                    out.push(b' ');
                    i += 1;
                    continue;
                }
                out.push(c);
                i += 1;
            }
            St::LineComment => {
                if c == b'\n' {
                    st = St::Code;
                    out.push(b'\n');
                } else {
                    out.push(b' ');
                }
                i += 1;
            }
            St::BlockComment => {
                if c == b'*' && next == b'/' {
                    out.push(b' ');
                    out.push(b' ');
                    st = St::Code;
                    i += 2;
                    continue;
                }
                if c == b'\n' {
                    out.push(b'\n');
                } else {
                    out.push(b' ');
                }
                i += 1;
            }
            St::Str | St::Char => {
                let quote = if st == St::Str { b'"' } else { b'\'' };
                if c == b'\\' && i + 1 < b.len() {
                    if blank_strings {
                        out.push(b' ');
                        if b[i + 1] == b'\n' {
                            out.push(b'\n');
                        } else {
                            out.push(b' ');
                        }
                    } else {
                        out.push(c);
                        out.push(b[i + 1]);
                    }
                    i += 2;
                    continue;
                }
                if c == quote {
                    if blank_strings {
                        out.push(b' ');
                    } else {
                        out.push(c);
                    }
                    st = St::Code;
                    i += 1;
                    continue;
                }
                if c == b'\n' {
                    // Unterminated literal: a raw newline ends it in every
                    // language we care about except Kotlin raw strings.
                    out.push(b'\n');
                    st = St::Code;
                    i += 1;
                    continue;
                }
                out.push(if blank_strings { b' ' } else { c });
                i += 1;
            }
            St::RawStr => {
                if c == b'"' && next == b'"' && i + 2 < b.len() && b[i + 2] == b'"' {
                    if blank_strings {
                        out.extend_from_slice(b"   ");
                    } else {
                        // CommentsOnly keeps string content verbatim, so it must
                        // keep the delimiters verbatim too. Blanking them while
                        // keeping the body would turn `"""com.x:1.0"""` into
                        // `   com.x:1.0   ` - the coordinate survives but the
                        // quotes around it do not, and a dependency scanner
                        // looking for a quoted coordinate stops matching.
                        out.extend_from_slice(b"\"\"\"");
                    }
                    st = St::Code;
                    i += 3;
                    continue;
                }
                if c == b'\n' {
                    out.push(b'\n');
                } else {
                    out.push(if blank_strings { b' ' } else { c });
                }
                i += 1;
            }
        }
    }

    debug_assert_eq!(out.len(), b.len(), "mask must preserve byte length");
    String::from_utf8(out).unwrap_or_else(|_| text.to_string())
}

/// Compute the 1-based (line, column) of a byte offset.
///
/// Column is counted in **characters**, not bytes, so that a file with Chinese
/// comments reports a column a human can find.
pub fn line_col(text: &str, offset: usize) -> (u32, u32) {
    let offset = offset.min(text.len());
    let mut line = 1u32;
    let mut line_start = 0usize;
    for (i, ch) in text.char_indices() {
        if i >= offset {
            break;
        }
        if ch == '\n' {
            line += 1;
            line_start = i + 1;
        }
    }
    let col = text[line_start..offset].chars().count() + 1;
    (line, col as u32)
}

/// The text of the line containing `offset`, trimmed, for reporting.
pub fn line_text(text: &str, offset: usize) -> String {
    let offset = offset.min(text.len());
    let start = text[..offset].rfind('\n').map(|i| i + 1).unwrap_or(0);
    let end = text[offset..]
        .find('\n')
        .map(|i| offset + i)
        .unwrap_or(text.len());
    text[start..end].trim().to_string()
}

#[cfg(test)]
mod tests {
    use super::*;

    #[test]
    fn masks_line_comments() {
        let src = "// AppsFlyerLib.init()\nval x = 1\n";
        let m = mask(src, QuoteStyle::Char);
        assert_eq!(m.len(), src.len());
        assert!(!m.contains("AppsFlyerLib"));
        assert!(m.contains("val x = 1"));
    }

    #[test]
    fn masks_block_comments() {
        let src = "/* AppsFlyerLib.init() */ val x = 1";
        let m = mask(src, QuoteStyle::Char);
        assert!(!m.contains("AppsFlyerLib"));
        assert!(m.contains("val x = 1"));
    }

    #[test]
    fn masks_string_literals() {
        let src = "val hint = \"call AppsFlyerLib.init()\"";
        let m = mask(src, QuoteStyle::Char);
        assert!(!m.contains("AppsFlyerLib"));
    }

    #[test]
    fn masks_raw_strings() {
        let src = "val s = \"\"\"\nAppsFlyerLib.init()\n\"\"\"";
        let m = mask(src, QuoteStyle::Char);
        assert!(!m.contains("AppsFlyerLib"));
    }

    #[test]
    fn char_style_masks_single_quotes() {
        let src = "val c = 'x'";
        let m = mask(src, QuoteStyle::Char);
        assert!(!m.contains("'x'"));
    }

    #[test]
    fn str_style_treats_single_quotes_as_strings() {
        let src = "implementation 'com.appsflyer:appsflyer-sdk:6.12.0'";
        let m = mask(src, QuoteStyle::Str);
        // The whole coordinate is inside the string -> masked away.
        assert!(!m.contains("com.appsflyer"));
    }

    #[test]
    fn comments_only_keeps_the_content_of_a_raw_string() {
        // The dependency scanner needs the coordinate that lives *inside* a
        // string literal. A Kotlin raw string is still a string literal, so
        // its content has to survive CommentsOnly exactly like a quoted one.
        let src = "implementation(\"\"\"com.appsflyer:appsflyer-sdk:6.12.0\"\"\")";
        let m = mask_with(src, QuoteStyle::Char, MaskMode::CommentsOnly);
        assert!(
            m.contains("com.appsflyer:appsflyer-sdk:6.12.0"),
            "the coordinate inside a raw string must survive, got: {m}"
        );
        assert_eq!(m.len(), src.len(), "masking must preserve byte offsets");
    }

    #[test]
    fn comments_and_strings_blanks_a_raw_string() {
        let src = "implementation(\"\"\"com.appsflyer:appsflyer-sdk:6.12.0\"\"\")";
        let m = mask_with(src, QuoteStyle::Char, MaskMode::CommentsAndStrings);
        assert!(
            !m.contains("com.appsflyer"),
            "a coordinate inside a raw string is still a string, got: {m}"
        );
        assert_eq!(m.len(), src.len(), "masking must preserve byte offsets");
    }

    #[test]
    fn line_col_counts_characters() {
        let src = "abc\n// 中文注释\nval x = 1";
        let offset = src.find("val").unwrap();
        let (line, col) = line_col(src, offset);
        assert_eq!(line, 3);
        assert_eq!(col, 1);
    }

    #[test]
    fn line_col_reports_column_inside_line() {
        let src = "val x = 1";
        let offset = src.find('1').unwrap();
        assert_eq!(line_col(src, offset), (1, 9));
    }
}
