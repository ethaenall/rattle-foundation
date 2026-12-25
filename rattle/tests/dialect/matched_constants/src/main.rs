// Copyright 2026 Open Rattle contributors
// SPDX-License-Identifier: Apache-2.0

//! A constant may be a pattern if no part of its value has a written `==` or is a function pointer, though
//! another value of its type does.

#[derive(Clone, Copy)]
struct Written(u8);

impl PartialEq for Written {
    fn eq(&self, other: &Written) -> bool {
        println!("compared {} and {}", self.0, other.0);
        true
    }
}

fn step(x: u8) -> u8 {
    x + 1
}

#[derive(PartialEq)]
enum Token {
    Name(String),
    Mark(Written),
    Run(fn(u8) -> u8),
    Number(u8),
    Pair { left: u8, right: Option<Written> },
    End,
}

const FIVE: Token = Token::Number(5);
const PAIR: Token = Token::Pair { left: 1, right: None };
const LAST: Token = Token::END;

impl Token {
    const END: Token = Token::End;
}

fn of_token(token: Token) -> &'static str {
    match token {
        Token::END => "end",
        FIVE => "five",
        PAIR => "pair",
        _ => "other",
    }
}

#[derive(PartialEq)]
struct Settings {
    call: Option<fn(u8) -> u8>,
    mark: Option<Written>,
    size: u8,
}

const PLAIN: Settings = Settings { call: None, mark: None, size: 3 };
const NONE: [Option<Written>; 2] = [None; 2];
const LIST: &[Token] = &[Token::Number(4), LAST];

// Values that take a walk to find.
const BLOCK: Token = {
    const INNER: Token = Token::End;
    INNER
};
const SHIFTED: Token = {
    let bits = 3;
    Token::Number(bits << 2)
};
const LARGER: Settings = Settings { size: 4, ..PLAIN };
const BORROWED: &Token = &Token::Number(1);
const TWICE: &&Token = &BORROWED;
const REPEATED: [Option<Written>; 3] = [const { None }; 3];
const TUPLE: (Token, u8) = (Token::Number(1), 3);
const FIRST: Token = TUPLE.0;
const OPTIONS: &[Option<Written>] = &[None, None];

#[derive(PartialEq)]
enum Tree {
    Many(&'static [Token]),
    Text(&'static str),
    Mark(Written),
}

const LEAVES: Tree = Tree::Many(&[Token::End, Token::Number(1)]);
const EMPTY: Tree = Tree::Many(&[]);
const WORD: Tree = Tree::Text("a");

fn of_tree(tree: Tree) -> &'static str {
    match tree {
        LEAVES => "leaves",
        EMPTY => "empty",
        WORD => "word",
        _ => "other",
    }
}

fn of_settings(settings: Settings) -> bool {
    matches!(settings, PLAIN)
}

fn main() {
    let tokens = [
        Token::Name(String::from("a")),
        Token::Mark(Written(1)),
        Token::Run(step),
        Token::Number(5),
        Token::Number(6),
        Token::Pair { left: 1, right: None },
        Token::Pair { left: 2, right: None },
        Token::Pair { left: 1, right: Some(Written(1)) },
        Token::End,
    ];
    for token in tokens {
        println!("{}", of_token(token));
    }

    println!("{}", of_settings(Settings { call: None, mark: None, size: 3 }));
    println!("{}", of_settings(Settings { call: Some(step), mark: None, size: 3 }));
    println!("{}", of_settings(Settings { call: None, mark: Some(Written(2)), size: 3 }));

    println!("{}", matches!([None, None], NONE));
    println!("{}", matches!([None, Some(Written(3))], NONE));
    println!("{}", matches!(&[Token::Number(4), Token::End][..], LIST));
    println!("{}", matches!(&[Token::Number(4)][..], LIST));

    println!("{} {}", matches!(Token::End, BLOCK), matches!(Token::Number(1), BLOCK));
    println!("{} {}", matches!(Token::Number(12), SHIFTED), matches!(Token::Number(3), SHIFTED));
    println!("{}", matches!(Settings { call: None, mark: None, size: 4 }, LARGER));
    println!("{} {}", matches!(&Token::Number(1), BORROWED), matches!(&Token::End, BORROWED));
    println!("{} {}", matches!(&&Token::Number(1), TWICE), matches!(&&Token::End, TWICE));
    println!("{}", matches!([None, None, None], REPEATED));
    println!("{} {}", matches!(Token::Number(1), FIRST), matches!(Token::End, FIRST));
    println!("{}", matches!(&[None, Some(Written(4))][..], OPTIONS));
    for tree in [
        Tree::Many(&[Token::End, Token::Number(1)]),
        Tree::Many(&[Token::End]),
        Tree::Many(&[]),
        Tree::Text("a"),
        Tree::Mark(Written(5)),
    ] {
        println!("{}", of_tree(tree));
    }
}
