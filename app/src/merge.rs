//! Two people changed the same note, one of them in this window.

/// What the note becomes, and the other text when there is no room for both.
#[derive(Debug, PartialEq)]
pub struct Merged {
    pub text: String,
    pub left_over: Option<String>,
}

/// The one stretch where two texts differ: (start, end in a, end in b).
pub fn difference(a: &[char], b: &[char]) -> (usize, usize, usize) {
    let start = a.iter().zip(b).take_while(|(x, y)| x == y).count();
    let end = a[start..].iter().rev().zip(b[start..].iter().rev()).take_while(|(x, y)| x == y).count();
    (start, a.len() - end, b.len() - end)
}

/// Put the change from base to theirs into mine, as long as it is somewhere else.
pub fn merge(base: &str, mine: &str, theirs: &str) -> Merged {
    let done = |text: &str| Merged { text: text.into(), left_over: None };
    if mine == base || mine == theirs {
        return done(theirs);
    }
    if theirs == base {
        return done(mine);
    }
    let [b, m, t] = [base, mine, theirs].map(|x| x.chars().collect::<Vec<char>>());
    let (m0, m1, m2) = difference(&b, &m);
    let (t0, t1, t2) = difference(&b, &t);
    let text: String = if t0 >= m1 {
        // Theirs comes after mine.
        m[..m2].iter().chain(&b[m1..t0]).chain(&t[t0..t2]).chain(&b[t1..]).collect()
    } else if m0 >= t1 {
        t[..t2].iter().chain(&b[t1..m0]).chain(&m[m0..m2]).chain(&b[m1..]).collect()
    } else {
        return Merged { text: mine.into(), left_over: Some(theirs.into()) };
    };
    Merged { text, left_over: None }
}

#[derive(Debug, PartialEq, Clone, Copy)]
pub enum Fate {
    Kept,
    Removed,
    Added,
}

/// Both texts as one run of stretches of words, for showing what changed.
pub fn words(old: &str, new: &str) -> Vec<(Fate, String)> {
    let (a, b): (Vec<&str>, Vec<&str>) = (old.split_whitespace().collect(), new.split_whitespace().collect());
    // Longest common run of words from every pair of places to the end.
    let mut best = vec![vec![0u32; b.len() + 1]; a.len() + 1];
    for i in (0..a.len()).rev() {
        for j in (0..b.len()).rev() {
            best[i][j] = if a[i] == b[j] { best[i + 1][j + 1] + 1 } else { best[i + 1][j].max(best[i][j + 1]) };
        }
    }
    let mut out: Vec<(Fate, String)> = Vec::new();
    let mut put = |fate: Fate, word: &str| match out.last_mut() {
        Some((f, text)) if *f == fate => {
            text.push(' ');
            text.push_str(word);
        }
        _ => out.push((fate, word.to_string())),
    };
    let (mut i, mut j) = (0, 0);
    while i < a.len() || j < b.len() {
        if i < a.len() && j < b.len() && a[i] == b[j] {
            put(Fate::Kept, a[i]);
            i += 1;
            j += 1;
        } else if j >= b.len() || (i < a.len() && best[i + 1][j] >= best[i][j + 1]) {
            put(Fate::Removed, a[i]);
            i += 1;
        } else {
            put(Fate::Added, b[j]);
            j += 1;
        }
    }
    out
}

#[cfg(test)]
mod tests {
    use super::*;

    fn text(base: &str, mine: &str, theirs: &str) -> String {
        let got = merge(base, mine, theirs);
        assert_eq!(got.left_over, None);
        got.text
    }

    #[test]
    fn a_change_elsewhere_comes_in() {
        assert_eq!(text("Buy film.", "Buy some film.", "Buy film.\n\nCall Alex."), "Buy some film.\n\nCall Alex.");
        assert_eq!(text("one two three", "one two four", "zero two three"), "zero two four");
        assert_eq!(text("Buy film.", "Buy film.", "Buy bread."), "Buy bread.");
        assert_eq!(text("Buy film.", "Buy bread.", "Buy film."), "Buy bread.");
        assert_eq!(text("", "mine", "mine"), "mine");
    }

    #[test]
    fn both_at_the_end_keeps_both() {
        assert_eq!(text("a", "a mine", "a theirs"), "a mine theirs");
    }

    #[test]
    fn the_same_place_keeps_mine_and_hands_back_theirs() {
        let got = merge("Buy film today", "Buy bread today", "Buy soap today");
        assert_eq!(got, Merged { text: "Buy bread today".into(), left_over: Some("Buy soap today".into()) });
    }

    #[test]
    fn shows_what_the_cleanup_did() {
        let got = words("Um, send it on Monday? No wait, Tuesday.", "Send it on Tuesday.");
        let all: Vec<_> = got.iter().map(|(f, t)| (*f, t.as_str())).collect();
        assert_eq!(
            all,
            [
                (Fate::Removed, "Um, send"),
                (Fate::Added, "Send"),
                (Fate::Kept, "it on"),
                (Fate::Removed, "Monday? No wait,"),
                (Fate::Kept, "Tuesday."),
            ]
        );
        assert_eq!(words("same", "same"), [(Fate::Kept, "same".to_string())]);
    }
}
