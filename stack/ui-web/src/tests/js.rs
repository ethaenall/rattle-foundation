use crate::js::{Answer, CallError, Response, call, call_snippet, fetch_snippet, is_function_name, ticks_snippet};
use crate::script::ScriptError;
use json::Value;

#[test]
fn only_dotted_identifiers_name_a_function() {
    for good in ["fetch", "localStorage.getItem", "$", "_a.b$.c9", "document.body.append"] {
        assert!(is_function_name(good), "{good:?}");
    }
    for bad in ["", ".", "a.", ".a", "a..b", "9a", "a b", "a()", "a;b", "a[0]", "a-b", "é", "a.b\n", "alert`1`"] {
        assert!(!is_function_name(bad), "{bad:?}");
        assert_eq!(call_snippet(bad, &[]), Err(CallError::BadName(bad.into())), "{bad:?}");
    }
}

#[test]
fn a_call_runs_on_its_owner_with_json_arguments() {
    let snippet = call_snippet("document.getElementById", &[Value::String("x".into())]).unwrap();
    assert_eq!(snippet, "const owner = globalThis.document;\nreturn await owner[\"getElementById\"](...JSON.parse(\"[\\\"x\\\"]\"));");
    let snippet = call_snippet("fetch", &[]).unwrap();
    assert_eq!(snippet, "const owner = globalThis;\nreturn await owner[\"fetch\"](...JSON.parse(\"[]\"));");
}

#[test]
fn no_argument_can_add_code_to_a_snippet() {
    let hostile = "\"); alert(1); (\"\n</script>\u{2028}`${x}`\\";
    let args = [Value::String(hostile.into())];
    let snippet = call_snippet("page.f", &args).unwrap();
    // Everything after the spread is exactly the JSON of the arguments, and
    // that JSON decodes back to the same text: JavaScript reads it as data,
    // a `__proto__` key too, since `JSON.parse` reads it and not the source.
    let json = snippet.strip_prefix("const owner = globalThis.page;\nreturn await owner[\"f\"](...JSON.parse(").unwrap().strip_suffix("));").unwrap();
    let text = json::decode(json).unwrap();
    assert_eq!(json::decode(text.as_str().unwrap()).unwrap(), Value::Array(args.to_vec()));
    assert!(!json.contains('\n'), "{json}");
    let snippet = fetch_snippet(hostile, hostile, Some(hostile));
    let first = snippet.split('\n').next().unwrap();
    let inner = first.strip_prefix("const response = await fetch(").unwrap().strip_suffix(");").unwrap();
    let (url, init) = inner.split_at(inner.find("\", {").unwrap() + 1);
    assert_eq!(json::decode(url).unwrap(), Value::String(hostile.into()));
    let init = json::decode(init.strip_prefix(", ").unwrap()).unwrap();
    assert_eq!(init.get("method"), Some(&Value::String(hostile.into())));
    assert_eq!(init.get("body"), Some(&Value::String(hostile.into())));
    assert_eq!(json::decode(fetch_snippet("u", "GET", None).split('\n').next().unwrap()
        .strip_prefix("const response = await fetch(\"u\", ").unwrap().strip_suffix(");").unwrap()).unwrap().get("body"), Some(&Value::Null));
}

#[test]
fn each_detail_the_page_sends_reads_as_one_answer() {
    assert_eq!(Answer::read(r#"{"message":3}"#), Some(Answer::Message(Value::Number(3.0))));
    assert_eq!(Answer::read(r#"{"result":null}"#), Some(Answer::Done(Value::Null)));
    assert_eq!(Answer::read(r#"{"error":"nope"}"#), Some(Answer::Failed("nope".into())));
    for other in ["", "3", "[]", "{}", r#"{"error":3}"#, r#"{"other":1}"#, r#"{"result":1,"message":2}"#, "{\"result\":"] {
        assert_eq!(Answer::read(other), None, "{other:?}");
    }
}

#[test]
fn a_fetch_result_reads_as_a_whole_status_and_a_body() {
    let read = |text: &str| Response::read(&json::decode(text).unwrap());
    assert_eq!(read(r#"{"status":200,"body":"hi"}"#), Some(Response { status: 200, body: "hi".into() }));
    assert_eq!(read(r#"{"status":0,"body":""}"#), Some(Response { status: 0, body: String::new() }));
    for bad in [r#"{"status":200.5,"body":""}"#, r#"{"status":-1,"body":""}"#, r#"{"status":1000,"body":""}"#,
                r#"{"status":"200","body":""}"#, r#"{"status":200}"#, r#"{"status":200,"body":1}"#, "[]"] {
        assert_eq!(read(bad), None, "{bad}");
    }
}

#[test]
fn ticks_count_up_to_the_last_and_return_it() {
    assert_eq!(ticks_snippet(10, 3), "for (let i = 1; i <= 3; i++) {\n  await new Promise(done => setTimeout(done, 10));\n  channel.send(i);\n}\nreturn 3;");
}

#[test]
fn a_call_outside_a_page_event_is_refused_like_a_script() {
    assert_eq!(call("sum", "f", &[]), Err(CallError::Script(ScriptError::NoPage)));
    assert_eq!(call("click", "f", &[]), Err(CallError::Script(ScriptError::BadChannel("click".into()))));
    assert_eq!(call("sum", "a b", &[]), Err(CallError::BadName("a b".into())));
}
