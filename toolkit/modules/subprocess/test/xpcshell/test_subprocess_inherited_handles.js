/* This Source Code Form is subject to the terms of the Mozilla Public
 * License, v. 2.0. If a copy of the MPL was not distributed with this
 * file, You can obtain one at http://mozilla.org/MPL/2.0/. */

"use strict";

const { ctypes } = ChromeUtils.importESModule(
  "moz-src:///toolkit/components/ctypes/ctypes.sys.mjs"
);

const TEST_SCRIPT = do_get_file("data_test_script.py").path;

/**
 * Creates a pipe whose write end the test hands to a subprocess.
 *
 * @returns {object} The pipe, with:
 *   - writeEnd: the number to pass in `inheritedHandles` and to the child.
 *   - read(): reads from the pipe and returns the text read, which is empty
 *     once every copy of the write end is closed.
 *   - close(): closes the read end.
 */
function createUnixPipe() {
  const { libc } = ChromeUtils.importESModule(
    "resource://gre/modules/subprocess/subprocess_unix.sys.mjs"
  );
  const { F_SETFD } = ChromeUtils.getLibcConstants();
  // Not exposed by ChromeUtils.getLibcConstants(); the value is the same on
  // Linux and macOS.
  const F_GETFD = 1;
  const FD_CLOEXEC = 1;

  const fds = ctypes.int.array(2)();
  equal(libc.pipe(fds), 0, "Created a pipe");
  const [readFd, writeFd] = [fds[0], fds[1]];
  // This process keeps the fd close-on-exec; the launch code hands the child
  // its own copy, which is not.
  equal(
    libc.fcntl(writeFd, F_SETFD, ctypes.int(FD_CLOEXEC)),
    0,
    "Set FD_CLOEXEC on the write end"
  );
  equal(
    libc.fcntl(writeFd, F_GETFD),
    FD_CLOEXEC,
    "The write end is close-on-exec"
  );

  return {
    writeEnd: writeFd,
    read() {
      const buffer = new ArrayBuffer(16);
      const count = +libc.read(readFd, buffer, buffer.byteLength);
      return new TextDecoder().decode(
        new Uint8Array(buffer, 0, Math.max(count, 0))
      );
    },
    close: () => libc.close(readFd),
  };
}

function createWindowsPipe() {
  const { libc, win32 } = ChromeUtils.importESModule(
    "resource://gre/modules/subprocess/subprocess_win.sys.mjs"
  );

  // Both ends are inheritable, but only the write end is named in
  // `inheritedHandles`, so the child must not get the read end.
  const secAttr = new win32.SECURITY_ATTRIBUTES();
  secAttr.nLength = win32.SECURITY_ATTRIBUTES.size;
  secAttr.bInheritHandle = true;

  const readHandle = win32.HANDLE();
  const writeHandle = win32.HANDLE();
  ok(
    libc.CreatePipe(
      readHandle.address(),
      writeHandle.address(),
      secAttr.address(),
      0
    ),
    "Created a pipe"
  );

  return {
    writeEnd: Number(ctypes.cast(writeHandle, ctypes.uintptr_t).value),
    read() {
      const buffer = new ArrayBuffer(16);
      const count = win32.DWORD();
      // Fails with ERROR_BROKEN_PIPE, reading nothing, once every copy of the
      // write end is closed.
      libc.ReadFile(
        readHandle,
        buffer,
        buffer.byteLength,
        count.address(),
        null
      );
      return new TextDecoder().decode(new Uint8Array(buffer, 0, count.value));
    },
    close: () => libc.CloseHandle(readHandle),
  };
}

add_task(async function test_subprocess_inherited_handles() {
  const isWindows = AppConstants.platform == "win";
  const pipe = isWindows ? createWindowsPipe() : createUnixPipe();

  let python = await Subprocess.pathSearch(Services.env.get("PYTHON"));
  if (isWindows) {
    // The virtualenv's python.exe runs the real interpreter as its own child.
    // Launch the real one, so that the process given the handle is the one
    // that writes to it.
    python = await getRealPythonExecutable(python);
  }

  const proc = await Subprocess.call({
    command: python,
    arguments: [
      "-u",
      TEST_SCRIPT,
      "write_inherited_handle",
      String(pipe.writeEnd),
    ],
    inheritedHandles: [pipe.writeEnd],
  });
  equal((await proc.wait()).exitCode, 0, "The subprocess exits cleanly");

  equal(pipe.read(), "ok", "The child wrote to the inherited handle");
  equal(
    pipe.read(),
    "",
    "The read end sees the end of the stream, so this process's copy of the write end was closed"
  );
  pipe.close();
});

add_task(async function test_subprocess_inherited_handles_invalid() {
  const invalid = [[4.5], [-1], ["5"], [100, 100]];
  if (AppConstants.platform != "win") {
    // The child's standard streams and exit monitor.
    invalid.push([0], [3]);
  }

  const command = await Subprocess.pathSearch(Services.env.get("PYTHON"));
  for (const inheritedHandles of invalid) {
    await Assert.rejects(
      Subprocess.call({ command, arguments: ["-V"], inheritedHandles }),
      /inheritedHandles must be distinct integers/,
      `Rejects inheritedHandles ${JSON.stringify(inheritedHandles)}`
    );
  }
});
