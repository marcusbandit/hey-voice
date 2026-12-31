//! Every word the app shows. Nothing else in the app holds text for the reader.
//! Placeholders are function arguments, so a sentence can be reordered freely.

// ---------- the window ----------

pub const APP: &str = "Voice";
pub const SPEECH: &str = "Stats";
pub const HISTORY: &str = "History";
pub const MEETINGS: &str = "Meetings";
pub const SCRATCHPAD: &str = "Scratchpad";
pub const WORDS: &str = "Words";
pub const COMMANDS: &str = "Commands";
pub const SETTINGS: &str = "Settings";
pub const TOUR: &str = "Show the tour";

pub const READY: &str = "Ready";
pub const LISTENING: &str = "Listening";
pub const TRANSCRIBING: &str = "Transcribing";
pub const TYPING: &str = "Typing";
pub const NOT_RUNNING: &str = "Stopped";
pub const START_SHORT: &str = "Start";

// ---------- when the daemon does not answer ----------

pub const DOWN_TITLE: &str = "Dictation is not running";
pub const START: &str = "Start dictation";
pub const OLD_TITLE: &str = "Dictation needs a restart";
pub const OLD_BODY: &str = "The version running now is older than this app.";
pub const REFUSED_TITLE: &str = "Dictation could not answer";
pub const TRY_AGAIN: &str = "Try again";
pub const TOO_LONG: &str = "Too long to save";
pub const NOT_SAVED: &str = "Not saved";
pub const NO_CLIENT: &str = "The voice tool is missing";
pub const CLIENT_TITLE: &str = "Something went wrong";
pub const NO_ANSWER: &str = "It took too long";

// ---------- shared buttons ----------

pub const ADD: &str = "Add";
pub const SAVE: &str = "Save";
pub const UNDO: &str = "Undo";
pub const DELETE: &str = "Delete";
pub const EDIT: &str = "Edit";
pub const COPY: &str = "Copy";
pub const COPIED: &str = "Copied";
pub const MOVE_UP: &str = "Move up";
pub const MOVE_DOWN: &str = "Move down";

// ---------- speech ----------

pub const RANGE_ALL: &str = "All";
pub const RANGE_30: &str = "30 days";
pub const RANGE_7: &str = "7 days";

pub const SPEECH_EMPTY_RANGE: &str = "Nothing said in this range";

pub const WORDS_SPOKEN: &str = "words";
pub const DICTATIONS_SPOKEN: &str = "dictations";
pub const FIG_HOURS: &str = "Spoken";
pub const FIG_SAVED: &str = "Saved over typing";
pub const FIG_DICTATIONS: &str = "Dictations";
pub const FIG_STREAK: &str = "Days in a row";
pub const FIG_VOCABULARY: &str = "Different words";
pub const FIG_CORRECTIONS: &str = "Corrected yourself";

pub const PER_DAY: &str = "Words per day";
pub const HEATMAP: &str = "When you talk";
pub const TOP_WORDS: &str = "Words you say most";
pub const TOP_PHRASES: &str = "Phrases you repeat";
pub const DISTINCTIVE: &str = "Said more in the last 30 days";
pub const PAUSE_WORDS: &str = "Words before a long pause";
pub const PAUSES: &str = "How long you pause";
pub const SENTENCES: &str = "Words in a sentence";
pub const OPENINGS: &str = "How you start";
pub const PACE: &str = "Pace compared to usual";
pub const FILLERS: &str = "Fillers in 100 words";
pub const FILLER_WORDS: &str = "Your fillers";
pub const LENGTHS: &str = "Length of a dictation";
pub const APPS: &str = "Where you dictate";
pub const USUAL: &str = "usual";

pub const WEEKDAYS: [&str; 7] = ["Monday", "Tuesday", "Wednesday", "Thursday", "Friday", "Saturday", "Sunday"];
pub const WEEKDAYS_SHORT: [&str; 7] = ["Mon", "Tue", "Wed", "Thu", "Fri", "Sat", "Sun"];
pub const MONTHS: [&str; 12] = [
    "January", "February", "March", "April", "May", "June", "July", "August", "September", "October", "November",
    "December",
];
pub const MONTHS_SHORT: [&str; 12] =
    ["Jan", "Feb", "Mar", "Apr", "May", "Jun", "Jul", "Aug", "Sep", "Oct", "Nov", "Dec"];

fn many(n: i64, one: &str, more: &str) -> String {
    format!("{} {}", number(n), if n == 1 { one } else { more })
}

/// 12345 as 12,345.
pub fn number(n: i64) -> String {
    let digits = n.unsigned_abs().to_string();
    let mut out = String::new();
    for (i, c) in digits.chars().enumerate() {
        if i > 0 && (digits.len() - i) % 3 == 0 {
            out.push(',');
        }
        out.push(c);
    }
    if n < 0 { format!("-{out}") } else { out }
}

pub fn hours(h: f64) -> String {
    if h < 1.0 { format!("{} min", (h * 60.0).round() as i64) } else { format!("{h:.1} h") }
}

pub fn date(day: i64, month: usize) -> String {
    format!("{day} {}", MONTHS_SHORT[month - 1])
}

pub fn date_long(weekday: usize, day: i64, month: usize) -> String {
    format!("{} {day} {}", WEEKDAYS[weekday], MONTHS[month - 1])
}

pub fn span(from: &str, to: &str) -> String {
    format!("{from} to {to}")
}

pub fn words_tip(when: &str, n: i64) -> String {
    format!("{when}, {}", many(n, "word", "words"))
}

/// A day whose dictations were counted before their words were kept.
pub fn wordless_tip(when: &str, dictations: i64) -> String {
    format!("{when}, {}, words not kept", many(dictations, "dictation", "dictations"))
}

pub fn hour_tip(weekday: usize, hour: usize, n: i64) -> String {
    format!("{} {hour:02}:00, {}", WEEKDAYS[weekday], many(n, "dictation", "dictations"))
}

/// "word" is said once in this many words.
pub fn every_tip(n: i64) -> String {
    if n <= 1 { "Every word".into() } else { format!("1 in {} words", number(n)) }
}

pub fn share_tip(percent: f64) -> String {
    format!("{percent:.0}%")
}

pub fn sentences_tip(range: &str, n: i64, percent: f64) -> String {
    format!("{range} words, {}, {percent:.0}%", many(n, "sentence", "sentences"))
}

pub fn pauses_tip(range: &str, n: i64, percent: f64) -> String {
    format!("{range} s, {}, {percent:.0}%", many(n, "pause", "pauses"))
}

pub fn lengths_tip(range: &str, n: i64, percent: f64) -> String {
    format!("{range} s, {}, {percent:.0}%", many(n, "dictation", "dictations"))
}

pub fn or_more(n: &str) -> String {
    format!("{n} or more")
}

pub fn half_under_words(n: &str) -> String {
    format!("Half are {n} words or fewer")
}

pub fn half_under_seconds(n: &str) -> String {
    format!("Half are {n} s or shorter")
}

pub fn pace_tip(week: &str, percent: f64) -> String {
    let size = percent.abs();
    if size < 0.05 {
        format!("Week of {week}, as usual")
    } else {
        format!("Week of {week}, {size:.1}% {}", if percent > 0.0 { "faster" } else { "slower" })
    }
}

pub fn fillers_tip(week: &str, n: f64) -> String {
    format!("Week of {week}, {n:.2}")
}

pub fn distinctive_tip(recent: i64, before: i64) -> String {
    format!("{} in the last 30 days, {} before", many(recent, "time", "times"), number(before))
}

pub fn longest_streak(n: i64) -> String {
    format!("Longest {}", number(n))
}

// ---------- history ----------

pub const SEARCH: &str = "Search";
pub const HISTORY_EMPTY: &str = "Nothing said yet";
pub const SEARCH_EMPTY: &str = "Nothing matches";
pub const TODAY: &str = "Today";
pub const YESTERDAY: &str = "Yesterday";
pub const PLAY: &str = "Play";
pub const AS_HEARD: &str = "As heard";
pub const SHOW_ALL: &str = "Show all";
pub const SHOW_LESS: &str = "Show less";
pub const DICTATION_DELETED: &str = "Dictation deleted";
pub const CANNOT_PLAY: &str = "Could not play recording";

// ---------- meetings ----------

pub const START_MEETING: &str = "Start a meeting";
pub const STOP_MEETING: &str = "Stop";
pub const MEETINGS_EMPTY: &str = "No meetings yet";
pub const SEARCH_OR_ASK: &str = "Search or ask";
pub const ASK: &str = "Ask";
pub const NO_ANSWER_FOUND: &str = "Your meetings do not answer that";
pub const SHOW_MORE: &str = "Show more";
pub const BACK_TO_MEETINGS: &str = "All meetings";
pub const RENAME: &str = "Rename";
pub const PAUSE: &str = "Pause";
pub const POSITION: &str = "Position";
pub const MEETING_DELETED: &str = "Meeting deleted";

pub const WAITING_TURN: &str = "Waiting to transcribe";
pub const WRITING_DOWN: &str = "Transcribing";
pub const SUMMING_UP: &str = "Writing notes";
pub const NOT_WRITTEN: &str = "Could not transcribe";
pub const NOT_SUMMED: &str = "Could not write notes";
pub const CUT_SHORT: &str = "The recording was cut short";
pub const NOTHING_HEARD: &str = "Nobody said anything";

pub const DECISIONS: &str = "Decisions";
pub const NEXT_STEPS: &str = "Next steps";
pub const TRANSCRIPT: &str = "Transcript";
pub const YOU: &str = "You";

/// 3753 as 1:02:33.
pub fn stamp(seconds: f64) -> String {
    let n = seconds.max(0.0) as i64;
    let (h, m, s) = (n / 3600, n / 60 % 60, n % 60);
    if h > 0 { format!("{h}:{m:02}:{s:02}") } else { format!("{m}:{s:02}") }
}

pub fn length(seconds: f64) -> String {
    let minutes = (seconds / 60.0).round() as i64;
    match (minutes / 60, minutes % 60) {
        _ if seconds < 60.0 => format!("{} s", seconds.max(0.0).round() as i64),
        (0, m) => format!("{m} min"),
        (h, 0) => format!("{h} h"),
        (h, m) => format!("{h} h {m} min"),
    }
}

pub fn joined(a: &str, b: &str) -> String {
    format!("{a}, {b}")
}

pub fn play_from(time: &str) -> String {
    format!("Play from {time}")
}

// ---------- scratchpad ----------

pub const NEW_NOTE: &str = "New note";
pub const NOTES_EMPTY: &str = "No notes yet";
pub const BLANK_NOTE: &str = "Empty note";
pub const ALL_NOTES: &str = "All notes";
pub const NOTE: &str = "Note";
pub const NOTE_DELETED: &str = "Note deleted";
pub const VERSIONS: &str = "Earlier versions";
pub const VERSIONS_EMPTY: &str = "No earlier versions";
pub const RESTORE: &str = "Restore";
pub const UNSAVED_TITLE: &str = "A note is not saved";
pub const KEEP_OPEN: &str = "Keep open";
pub const CLOSE_ANYWAY: &str = "Close anyway";

// ---------- words ----------

pub const SUGGESTED: &str = "Suggested";
pub const REJECTED: &str = "Rejected";
pub const SNIPPETS: &str = "Snippets";
pub const DICTIONARY: &str = "Dictionary";
pub const CANNOT_OPEN: &str = "Could not open an editor";
pub const USE_SPELLING: &str = "Use";
pub const REJECT_SPELLING: &str = "Reject";
pub const ADD_SPELLING: &str = "Add a spelling";
pub const HEARD: &str = "Heard";
pub const WRITTEN: &str = "Written";
pub const ADD_SNIPPET: &str = "Add a snippet";
pub const EDIT_SNIPPET: &str = "Edit snippet";
pub const TRIGGER: &str = "When you say";
pub const SPELLING_DELETED: &str = "Spelling deleted";
pub const SNIPPET_DELETED: &str = "Snippet deleted";

pub fn times(n: i64) -> String {
    many(n, "time", "times")
}

// ---------- commands ----------

pub const REWRITES: &str = "Rewrites";
pub const AFTER_EVERY: &str = "After every dictation";
pub const NO_REWRITE: &str = "Nothing";
pub const ADD_REWRITE: &str = "Add a rewrite";
pub const EDIT_REWRITE: &str = "Edit rewrite";
pub const NAME: &str = "Name";
pub const PROMPT: &str = "Instruction";
pub const REWRITE_DELETED: &str = "Rewrite deleted";

pub const SAY_IT: &str = "Say it";
/// What to say, and what it does when the words do not tell.
pub const SPOKEN: [(&str, &str); 8] = [
    ("Hey Voice, make this shorter", "Changes the selected text"),
    ("Hey Voice, thank Alex for the photos", "Writes something new"),
    ("Hey Voice, look up ferry times", "Opens Perplexity"),
    ("Hey Voice, start a meeting", ""),
    ("Hey Voice, take a note: buy film", "Goes to the scratchpad"),
    ("Press enter", "Sends the message"),
    ("New line", ""),
    ("New paragraph", ""),
];

pub const KEYS: &str = "Keys";
pub const NO_KEY: &str = "No key";
pub const KEY_DICTATE: &str = "Dictate";
pub const KEY_STREAM: &str = "Type while you talk";
pub const KEY_COMMAND: &str = "Give a command";
pub const KEY_UNDO: &str = "Swap for the words as heard";
pub const KEY_RETYPE: &str = "Type the last dictation again";
pub const KEY_LANGUAGE: &str = "Change language while talking";
pub const KEY_CANCEL: &str = "Cancel while talking";

// ---------- settings ----------

pub const CLEANUP: &str = "Cleanup";
pub const STRENGTH: &str = "Strength";
pub const LEVELS: [(&str, &str); 4] = [("none", "None"), ("light", "Light"), ("medium", "Medium"), ("high", "High")];
pub const LONGEST_WAIT: &str = "Longest wait";
pub const LEARN: &str = "Learn spellings from corrections";
pub const SAID: &str = "Said";
pub const TYPED: &str = "Typed";

/// The same invented sentence, as each strength leaves it. In the first one,
/// [[ ]] marks what the cleanup takes out at medium.
pub const EXAMPLE_SAID: &str = "[[Um, can you,]] can you send the report to Alex on [[Monday? No wait,]] Tuesday? \
And, [[uh,]] thank them for the photos.";
pub fn example_typed(level: &str) -> &'static str {
    match level {
        "none" => "Um, can you, can you send the report to Alex on Monday? No wait, Tuesday? And, uh, thank them for the photos.",
        "light" => "Can you send the report to Alex on Monday? No wait, Tuesday? And thank them for the photos.",
        "high" => "Can you send the report to Alex on Tuesday and thank them for the photos?",
        _ => "Can you send the report to Alex on Tuesday? And thank them for the photos.",
    }
}

pub fn seconds(s: f64) -> String {
    format!("{s:.1} s")
}

pub const OUTPUT: &str = "Output";
pub const OUTPUTS: [(&str, &str); 4] = [("auto", "Auto"), ("type", "Type"), ("paste", "Paste"), ("copy", "Copy")];

pub const LANGUAGES_SPOKEN: &str = "Languages";
pub const ADD_LANGUAGE: &str = "Add a language";
/// What Whisper can hear, by its own codes.
#[rustfmt::skip]
pub const LANGUAGES: [(&str, &str); 100] = [
    ("af", "Afrikaans"),
    ("sq", "Albanian"),
    ("am", "Amharic"),
    ("ar", "Arabic"),
    ("hy", "Armenian"),
    ("as", "Assamese"),
    ("az", "Azerbaijani"),
    ("ba", "Bashkir"),
    ("eu", "Basque"),
    ("be", "Belarusian"),
    ("bn", "Bengali"),
    ("bs", "Bosnian"),
    ("br", "Breton"),
    ("bg", "Bulgarian"),
    ("my", "Burmese"),
    ("yue", "Cantonese"),
    ("ca", "Catalan"),
    ("zh", "Chinese"),
    ("hr", "Croatian"),
    ("cs", "Czech"),
    ("da", "Danish"),
    ("nl", "Dutch"),
    ("en", "English"),
    ("et", "Estonian"),
    ("fo", "Faroese"),
    ("fi", "Finnish"),
    ("fr", "French"),
    ("gl", "Galician"),
    ("ka", "Georgian"),
    ("de", "German"),
    ("el", "Greek"),
    ("gu", "Gujarati"),
    ("ht", "Haitian Creole"),
    ("ha", "Hausa"),
    ("haw", "Hawaiian"),
    ("he", "Hebrew"),
    ("hi", "Hindi"),
    ("hu", "Hungarian"),
    ("is", "Icelandic"),
    ("id", "Indonesian"),
    ("it", "Italian"),
    ("ja", "Japanese"),
    ("jw", "Javanese"),
    ("kn", "Kannada"),
    ("kk", "Kazakh"),
    ("km", "Khmer"),
    ("ko", "Korean"),
    ("lo", "Lao"),
    ("la", "Latin"),
    ("lv", "Latvian"),
    ("ln", "Lingala"),
    ("lt", "Lithuanian"),
    ("lb", "Luxembourgish"),
    ("mk", "Macedonian"),
    ("mg", "Malagasy"),
    ("ms", "Malay"),
    ("ml", "Malayalam"),
    ("mt", "Maltese"),
    ("mi", "Maori"),
    ("mr", "Marathi"),
    ("mn", "Mongolian"),
    ("ne", "Nepali"),
    ("no", "Norwegian"),
    ("nn", "Nynorsk"),
    ("oc", "Occitan"),
    ("ps", "Pashto"),
    ("fa", "Persian"),
    ("pl", "Polish"),
    ("pt", "Portuguese"),
    ("pa", "Punjabi"),
    ("ro", "Romanian"),
    ("ru", "Russian"),
    ("sa", "Sanskrit"),
    ("sr", "Serbian"),
    ("sn", "Shona"),
    ("sd", "Sindhi"),
    ("si", "Sinhala"),
    ("sk", "Slovak"),
    ("sl", "Slovenian"),
    ("so", "Somali"),
    ("es", "Spanish"),
    ("su", "Sundanese"),
    ("sw", "Swahili"),
    ("sv", "Swedish"),
    ("tl", "Tagalog"),
    ("tg", "Tajik"),
    ("ta", "Tamil"),
    ("tt", "Tatar"),
    ("te", "Telugu"),
    ("th", "Thai"),
    ("bo", "Tibetan"),
    ("tr", "Turkish"),
    ("tk", "Turkmen"),
    ("uk", "Ukrainian"),
    ("ur", "Urdu"),
    ("uz", "Uzbek"),
    ("vi", "Vietnamese"),
    ("cy", "Welsh"),
    ("yi", "Yiddish"),
    ("yo", "Yoruba"),
];

pub const MICROPHONES: &str = "Microphones";
pub const SYSTEM_MICROPHONE: &str = "System default";
pub const UNPLUGGED: &str = "Not plugged in";
pub const RANK_IT: &str = "Add to list";
pub const UNRANK_IT: &str = "Remove from list";

// ---------- sound ----------

pub const SOUND_APPS: &str = "Apps";
pub const EVERYWHERE: &str = "Sound while you talk";
pub const MUSIC: &str = "Music and videos";
pub const OTHER_SOUND: &str = "Games and calls";
pub const DIM_TO: &str = "Dim to";
pub const ADD_APP: &str = "Add an app by name";
pub const NOTHING_PLAYING: &str = "Nothing is playing";
pub const WAITING: &str = "Waiting for you to finish";
pub const PLAYING: &str = "Playing";
pub const NOT_PLAYING: &str = "Not playing";
pub const HOLD: &str = "Hold to try";
pub const LET_GO: &str = "Let go to bring it back";

pub const PLAYER_CHOICES: [(&str, &str); 3] = [("pause", "Pause"), ("dim", "Dim"), ("nothing", "Keep playing")];
pub const OTHER_CHOICES: [(&str, &str); 3] = [("nothing", "Leave it"), ("dim", "Dim"), ("mute", "Mute")];
pub const APP_CHOICES: [(&str, &str); 4] =
    [("pause", "Pause"), ("dim", "Dim"), ("mute", "Mute"), ("nothing", "Keep")];

/// An app without a rule of its own, and what happens to it.
pub const USUAL_SOUND: &str = "Default";
pub fn usual_sound(what: &str) -> String {
    format!("Default: {what}")
}

pub fn percent(n: i64) -> String {
    format!("{n}%")
}

/// Under a rule whose app is called something else than the text it looks for.
pub fn rule_matches(m: &str) -> String {
    format!("Anything named \"{m}\"")
}

// ---------- the tour ----------

pub const SKIP: &str = "Skip";
pub const NEXT: &str = "Next";
pub const BACK: &str = "Back";
pub const DONE: &str = "Done";

pub const TOUR_START: &str = "Press the key, talk, press again";
pub const TOUR_START_BODY: &str = "Your words land wherever you were typing.";
pub const TOUR_KEY_CONFIG: &str = "Add this line to your desktop's config file:";
pub const TOUR_KEY_SETTINGS: &str = "Give this command a key in system keyboard settings:";
pub const TOUR_TRY: &str = "Try it here";
pub const TOUR_LANGUAGES: &str = "Which languages do you speak?";
pub const TOUR_LANGUAGES_BODY: &str = "Dictation starts in the first language.";
pub const TOUR_SOUND: &str = "Music steps aside while you talk";
pub const TOUR_SOUND_BODY: &str =
    "It pauses when you press the dictation key and resumes when you let go.";
pub const TOUR_CLEANUP: &str = "Say it messy, get it clean";
pub const TOUR_CLEANUP_BODY: &str = "The cleanup runs on this computer. Text can arrive about a second later.";
pub const TOUR_COMMANDS: &str = "Tell it what to do";
pub const TOUR_COMMANDS_BODY: &str =
    "Select text and start with \"Hey Voice\". Only \"look up\" and \"ask Perplexity\" send anything off this computer.";
pub const TOUR_SELECTED: &str = "Selected";
pub const TOUR_COMMAND_BEFORE: &str =
    "I was wondering if it might be possible for us to maybe move the picnic to Saturday instead.";
pub const TOUR_COMMAND_SAID: &str = "Hey Voice, make this shorter";
pub const TOUR_COMMAND_AFTER: &str = "Can we move the picnic to Saturday?";
pub const TOUR_WORDS: &str = "Correct a word once";
pub const TOUR_WORDS_BODY: &str = "It learns a spelling when you fix it right after dictating.";
pub const TOUR_WORD_LINE: [&str; 2] = ["Send it to ", ""];
pub const TOUR_WORD_HEARD: &str = "Alex Eggsample";
pub const TOUR_WORD_WRITTEN: &str = "Alex Example";
pub const TOUR_FIRST: &str = "First time";
pub const TOUR_AFTER: &str = "After that";
pub const TOUR_STATS: &str = "See how you talk";
pub const TOUR_STATS_BODY: &str = "Your words, pauses and habits. They stay on this computer.";
pub const TOUR_EXAMPLE: &str = "Example";
pub const TOUR_MEETINGS: &str = "Talk, and get the notes";
pub const TOUR_MEETINGS_BODY: &str = "A meeting records your microphone and everything this computer plays. \
It all stays on this computer. Tell the others you are recording.\n\nIt cannot tell the others apart. \
Anything you dictate during the meeting ends up in the transcript.";
pub const TOUR_MEETING_SAID: &str = "Hey Voice, start a meeting";
pub const TOUR_MEETING_NOTES: [(&str, &str, &str, &str); 2] = [
    (DECISIONS, "", "The picnic moves to Saturday.", "4:14"),
    (NEXT_STEPS, YOU, "Send Alex Example the ferry times.", "9:32"),
];
