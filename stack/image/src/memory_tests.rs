//! How much memory resizing takes, measured by an allocator that notes the
//! largest block each thread asks for. Built with rustc only: `tests.rs`
//! has the tests that need no allocator of their own.

use std::alloc::{GlobalAlloc, Layout, System};
use std::cell::Cell;

use crate::{Image, resize};

struct Noting;

thread_local! {
    static LARGEST: Cell<usize> = const { Cell::new(0) };
}

fn note(size: usize) {
    let _ = LARGEST.try_with(|largest| largest.set(largest.get().max(size)));
}

// SAFETY: each call goes to the system's allocator as it came.
unsafe impl GlobalAlloc for Noting {
    unsafe fn alloc(&self, layout: Layout) -> *mut u8 {
        note(layout.size());
        unsafe { System.alloc(layout) }
    }

    unsafe fn alloc_zeroed(&self, layout: Layout) -> *mut u8 {
        note(layout.size());
        unsafe { System.alloc_zeroed(layout) }
    }

    unsafe fn dealloc(&self, block: *mut u8, layout: Layout) {
        unsafe { System.dealloc(block, layout) }
    }

    unsafe fn realloc(&self, block: *mut u8, layout: Layout, size: usize) -> *mut u8 {
        note(size);
        unsafe { System.realloc(block, layout, size) }
    }
}

#[global_allocator]
static ALLOCATOR: Noting = Noting;

#[test]
fn a_picture_made_wider_and_lower_takes_no_more_than_the_larger_of_the_two() {
    // Four floats a pixel is what each step holds. New width × old height would be 64 times the larger picture.
    for (w, h, nw, nh) in [(1, 2048, 512, 8), (2048, 1, 8, 512), (3, 700, 100, 21), (64, 64, 32, 32)] {
        let image = Image::new(w, h, vec![200; (w * h * 4) as usize]).unwrap();
        LARGEST.set(0);
        let out = resize(&image, nw, nh).unwrap();
        let largest = LARGEST.get();
        assert!(out.pixels().iter().all(|&b| b == 200), "{w} × {h} to {nw} × {nh}");
        let pixels = (w * h).max(nw * nh) as usize;
        assert!(largest <= pixels * 16, "{w} × {h} to {nw} × {nh}: a block of {largest} bytes for {pixels} pixels");
    }
}
