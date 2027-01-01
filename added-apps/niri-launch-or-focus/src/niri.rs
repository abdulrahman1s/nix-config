//! Requests to niri over one connection to its socket.

use std::io::{BufRead, BufReader, Write};
use std::os::unix::net::UnixStream;

use serde_json::{Value, json};

pub type Result<T> = std::result::Result<T, String>;

pub struct Niri(BufReader<UnixStream>);

impl Niri {
    pub fn connect() -> Result<Self> {
        let socket = std::env::var("NIRI_SOCKET").map_err(|_| "niri is not running")?;
        let stream = UnixStream::connect(socket).map_err(|error| format!("niri: {error}"))?;
        Ok(Self(BufReader::new(stream)))
    }

    pub fn ask(&mut self, request: &Value) -> Result<Value> {
        let mut exchange = || {
            let request = format!("{request}\n");
            self.0.get_mut().write_all(request.as_bytes())?;
            let mut reply = String::new();
            self.0.read_line(&mut reply)?;
            Ok::<_, std::io::Error>(serde_json::from_str::<Value>(&reply)?)
        };
        let mut reply = exchange().map_err(|error| format!("niri: {error}"))?;
        match reply.get("Err") {
            Some(error) => Err(format!("niri: {error}")),
            None => Ok(reply["Ok"].take()),
        }
    }

    /// The answer to a request without arguments, which niri wraps in its name.
    pub fn get(&mut self, name: &str) -> Result<Value> {
        Ok(self.ask(&json!(name))?[name].take())
    }

    pub fn act(&mut self, action: &str, arguments: Value) -> Result<()> {
        self.ask(&json!({"Action": {action: arguments}})).map(drop)
    }

    pub fn focus(&mut self, window: u64) -> Result<()> {
        self.act("FocusWindow", json!({"id": window}))
    }
}
