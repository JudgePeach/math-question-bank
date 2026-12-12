//! Structural MTEF v5 subset for the tabbed-interval fixture.
type Parse<T> = Result<T, &'static str>;

struct Reader<'a>(&'a [u8]);

impl Reader<'_> {
    fn byte(&mut self) -> Parse<u8> {
        let (&n, rest) = self.0.split_first().ok_or("truncated MTEF")?;
        self.0 = rest;
        Ok(n)
    }

    fn word(&mut self) -> Parse<u16> {
        Ok(u16::from_le_bytes([self.byte()?, self.byte()?]))
    }

    fn number(&mut self) -> Parse<u16> {
        match self.byte()? {
            255 => self.word(),
            n => Ok(n.into()),
        }
    }

    fn string(&mut self) -> Parse<()> {
        for _ in 0..4096 {
            if self.byte()? == 0 {
                return Ok(());
            }
        }
        Err("unterminated MTEF string")
    }

    fn dimensions(&mut self) -> Parse<()> {
        let mut left = self.byte()?;
        while left != 0 {
            let packed = self.byte()?;
            if packed >> 4 == 15 {
                left -= 1;
            }
            if left != 0 && packed & 15 == 15 {
                left -= 1;
            }
        }
        Ok(())
    }

    fn character(&mut self) -> Parse<String> {
        let flags = self.byte()?;
        if flags & !4 != 0 {
            return Err("unsupported character attributes");
        }
        self.number()?;
        let code = self.word()?;
        if flags == 4 {
            self.byte()?;
        }
        match char::from_u32(code.into()) {
            Some('≤') => Ok("\\le ".into()),
            Some(c) if c.is_ascii_alphanumeric() || "+-=<>".contains(c) => Ok(c.to_string()),
            _ => Err("unsupported MTCode"),
        }
    }

    fn line(&mut self, depth: u8) -> Parse<String> {
        let options = self.byte()?;
        if options & !2 != 0 {
            return Err("unsupported line");
        }
        if options == 2 {
            for _ in 0..self.byte()? {
                if self.byte()? > 4 {
                    return Err("invalid tab");
                }
                self.word()?;
            }
        }
        Ok(self.nodes(depth + 1)?.concat())
    }

    fn fraction(&mut self, depth: u8) -> Parse<String> {
        if [self.byte()?, self.byte()?, self.byte()?, self.byte()?] != [0, 11, 0, 0] {
            return Err("unsupported template");
        }
        let parts = self.nodes(depth + 1)?;
        match parts.as_slice() {
            [a, b] if !a.is_empty() && !b.is_empty() => Ok(format!(r"\dfrac{{{a}}}{{{b}}}")),
            _ => Err("invalid fraction"),
        }
    }

    fn nodes(&mut self, depth: u8) -> Parse<Vec<String>> {
        if depth > 32 {
            return Err("MTEF depth");
        }
        let mut parts = Vec::new();
        loop {
            match self.byte()? {
                0 => return Ok(parts),
                1 => parts.push(self.line(depth)?),
                2 => parts.push(self.character()?),
                3 => parts.push(self.fraction(depth)?),
                10..=14 => (),
                17 => {
                    self.number()?;
                    self.string()?;
                }
                18 => {
                    self.byte()?;
                    self.dimensions()?;
                    self.dimensions()?;
                    for _ in 0..self.byte()? {
                        if self.number()? != 0 {
                            self.byte()?;
                        }
                    }
                }
                19 => self.string()?,
                _ => return Err("unsupported MTEF record"),
            }
        }
    }
}

pub fn decode(bytes: &[u8]) -> Parse<String> {
    let mut reader = Reader(bytes);
    if bytes.len() > 65536
        || reader.byte()? != 5
        || reader.byte()? > 1
        || reader.byte()? > 1
        || reader.byte()? < 4
    {
        return Err("invalid MTEF v5 header");
    }
    reader.byte()?;
    reader.string()?;
    reader.byte()?;
    let text = reader.nodes(0)?.concat();
    if text.is_empty() || reader.0.iter().any(|&b| b != 0) {
        return Err("incomplete MTEF");
    }
    Ok(text)
}

#[test]
fn tabbed_interval() {
    let hex = include_str!("../../../../tests/fixtures/mtef/tabbed_interval.hex");
    let normalized = hex.split_whitespace().collect::<String>();
    let (pairs, remainder) = normalized.as_bytes().as_chunks::<2>();
    assert!(remainder.is_empty());
    let raw: Vec<u8> = pairs
        .iter()
        .map(|s| u8::from_str_radix(std::str::from_utf8(s).unwrap(), 16).unwrap())
        .collect();
    assert_eq!(decode(&raw).unwrap(), r"\dfrac{1}{2}\le m<\dfrac{3}{4}");
    for end in 0..raw.len() - 1 {
        assert!(decode(&raw[..end]).is_err());
    }
    assert!(decode(&[raw.as_slice(), &[1]].concat()).is_err());
}
