//! Cua's macOS window input for ctypes. Positions are fractions of the window, title bar included. 0 means done.
use platform_macos::input::{interactive::*, mouse::{click_pid, Aim, PidClick}, skylight};
use std::ffi::{c_char, CStr};

fn code<T>(result: Result<T, InteractiveInputError>) -> i32 {
    match result {
        Ok(_) => 0,
        Err(error) => {
            eprintln!("cua: {error}");
            1
        }
    }
}

fn dispatch(session: *const InteractiveInputSession, event: InteractiveInputEvent) -> i32 {
    match unsafe { session.as_ref() } {
        Some(session) => code(session.dispatch(InteractiveInputBatch { first_sequence: 0, events: vec![event] })),
        None => 2,
    }
}

/// Input that never activates the window. Null when it cannot be opened.
#[no_mangle]
pub extern "C" fn cua_open(pid: i32, window_id: u32) -> *mut InteractiveInputSession {
    let config = InteractiveInputConfig {
        pid, window_id, region: None, delivery_mode: InteractiveDeliveryMode::Background, queue_capacity: 32,
    };
    match InteractiveInputSession::open(config) {
        Ok(session) => Box::into_raw(Box::new(session)),
        Err(error) => {
            eprintln!("cua: {error}");
            std::ptr::null_mut()
        }
    }
}

/// # Safety
/// `session` comes from `cua_open` and is not used afterwards.
#[no_mangle]
pub unsafe extern "C" fn cua_close(session: *mut InteractiveInputSession) {
    if !session.is_null() {
        drop(Box::from_raw(session));
    }
}

fn held(mask: u32) -> Vec<Modifier> {
    [Modifier::Shift, Modifier::Control, Modifier::Option, Modifier::Command]
        .into_iter().enumerate().filter(|(bit, _)| mask >> bit & 1 == 1).map(|(_, m)| m).collect()
}

/// phase: 0 move, 1 press, 2 release, 3 move in a browser. button: 0 left, 1 right, 2 middle. With a button down a move is a drag.
/// A browser ignores a move from the background. A drag without a press reaches its page as a move with no button down.
/// modifiers: bits for Shift, Control, Option, Command.
#[no_mangle]
pub extern "C" fn cua_pointer(session: *const InteractiveInputSession, phase: i32, button: i32, modifiers: u32, x: f64, y: f64) -> i32 {
    let button = match button { 0 => PointerButton::Left, 1 => PointerButton::Right, 2 => PointerButton::Middle, _ => return 2 };
    let (phase, button) = match phase {
        0 => (PointerPhase::Move, None),
        1 => (PointerPhase::Down, Some(button)),
        2 => (PointerPhase::Up, Some(button)),
        3 => (PointerPhase::Move, Some(button)),
        _ => return 2,
    };
    dispatch(session, InteractiveInputEvent::Pointer { phase, button, x_normalized: x, y_normalized: y, modifiers: held(modifiers) })
}

/// Which click in a row the next press and release are: 2 for the second of a double click.
#[no_mangle]
pub extern "C" fn cua_clicks(count: i32) {
    CLICKS.store(count.into(), std::sync::atomic::Ordering::SeqCst);
}

/// Positive scrolls down and right, in pixels.
#[no_mangle]
pub extern "C" fn cua_scroll(session: *const InteractiveInputSession, x: f64, y: f64, down: f64, right: f64) -> i32 {
    dispatch(session, InteractiveInputEvent::Scroll {
        x_normalized: x, y_normalized: y, delta_x: -right, delta_y: -down,
        phase: GesturePhase::None, momentum_phase: GesturePhase::None, precise: true,
    })
}

/// # Safety
/// `key` is a C string.
#[no_mangle]
pub unsafe extern "C" fn cua_key(session: *const InteractiveInputSession, key: *const c_char, down: bool, modifiers: u32) -> i32 {
    if key.is_null() {
        return 2;
    }
    match CStr::from_ptr(key).to_str() {
        Ok(key) => dispatch(session, InteractiveInputEvent::Key {
            key: key.to_owned(), state: if down { KeyState::Down } else { KeyState::Up }, modifiers: held(modifiers), repeat: false,
        }),
        Err(_) => 2,
    }
}

/// # Safety
/// `text` is a C string.
#[no_mangle]
pub unsafe extern "C" fn cua_text(session: *const InteractiveInputSession, text: *const c_char) -> i32 {
    if text.is_null() {
        return 2;
    }
    match CStr::from_ptr(text).to_str() {
        Ok(text) => dispatch(session, InteractiveInputEvent::TextCommit { text: text.to_owned() }),
        Err(_) => 2,
    }
}

/// Makes the window the selected one inside its app, so that the first press reaches its content.
#[no_mangle]
pub extern "C" fn cua_select(pid: i32, window_id: u32) -> bool {
    skylight::post_window_key_records(pid, None, window_id)
}

/// The same for a window of the app in front after a field that floats over it took the keyboard. That app still counts itself
/// active and ignores `cua_select`, so it has to let go first. Cua waits for that only when the window to let go is another
/// one, and no window has the number 0.
#[no_mangle]
pub extern "C" fn cua_again(pid: i32, window_id: u32) -> bool {
    skylight::post_window_key_records(pid, Some(0), window_id)
}

/// A window that was not the selected one takes the first click for its focus only and drops it, even after `cua_select`.
/// This sends it a click far outside, where nothing is, so that the next one counts. x and y are the pointer's place on
/// the screen, the others that in the window.
#[no_mangle]
pub extern "C" fn cua_wake(pid: i32, window_id: u32, x: f64, y: f64, inside_x: f64, inside_y: f64) -> bool {
    let aim = Aim { screen: (x, y), window: Some((window_id, (inside_x, inside_y))) };
    click_pid(pid, aim, PointerButton::Left, 1, PidClick::Background, &|| false).is_ok()
}

/// Brings exactly this window to the front with the keyboard, as a person's click would.
#[no_mangle]
pub extern "C" fn cua_front(pid: i32, window_id: u32) -> bool {
    skylight::make_exact_window_key(pid, window_id)
}

/// The process that is in front now, 0 when unknown.
#[no_mangle]
pub extern "C" fn cua_front_app() -> i32 {
    skylight::front_process_pid().unwrap_or(0)
}

/// Gives the keyboard to this window and leaves the order of the windows on the screen as it is.
#[no_mangle]
pub extern "C" fn cua_keyboard(pid: i32, window_id: u32) -> bool {
    skylight::set_front_process_persistently(pid, window_id)
}

/// Puts this window on top of the others and leaves the keyboard where it is.
#[no_mangle]
pub extern "C" fn cua_raise(pid: i32, window_id: u32) -> bool {
    platform_macos::ax::bindings::raise_exact_window_of_pid(pid, window_id)
}
