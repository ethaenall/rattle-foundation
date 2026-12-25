// What the test of `Command` asks C: built as a library for the test itself, and as the program that it starts.

#include <errno.h>
#include <fcntl.h>
#include <pthread.h>
#include <signal.h>
#include <stdio.h>
#include <stdlib.h>
#include <string.h>
#include <sys/resource.h>
#include <sys/wait.h>
#include <unistd.h>

enum { TABLE = 10240 };

int open_descriptors(void) {
    int count = 0;
    for (int fd = 0; fd < TABLE; fd++) count += fcntl(fd, F_GETFD) >= 0;
    return count;
}

// Leaves one open without FD_CLOEXEC, and then lowers the limit below it.
int open_high_descriptor(int fd) {
    struct rlimit limit;
    if (getrlimit(RLIMIT_NOFILE, &limit)) abort();
    limit.rlim_cur = TABLE;
    if (setrlimit(RLIMIT_NOFILE, &limit) || dup2(0, fd) != fd) {
        perror("this test needs 10240 descriptors (ulimit -Hn)");
        return -1;
    }
    limit.rlim_cur = 256;
    return setrlimit(RLIMIT_NOFILE, &limit) ? -1 : fd;
}

void block_usr1(void) {
    sigset_t set;
    sigemptyset(&set);
    sigaddset(&set, SIGUSR1);
    if (pthread_sigmask(SIG_SETMASK, &set, NULL)) abort();
}

// Darwin's mask as it is: bit n - 1 is Darwin's signal n.
void block_signals(unsigned mask) {
    sigset_t set = mask;
    if (pthread_sigmask(SIG_SETMASK, &set, NULL)) abort();
}

unsigned blocked_signals(void) {
    sigset_t set;
    if (pthread_sigmask(SIG_SETMASK, NULL, &set)) abort();
    return set;
}

// How many children, running or ended, this process has not waited for: 0, or 1 for any number.
int has_children(void) {
    siginfo_t info;
    return waitid(P_ALL, 0, &info, WEXITED | WNOHANG | WNOWAIT) == 0 || errno != ECHILD;
}

static pid_t first;

static void at_exit(void) {
    static const char child[] = "a child ran the handlers of exit\n";
    static const char parent[] = "the parent ran the handlers of exit\n";
    if (getpid() == first) write(1, parent, sizeof parent - 1);
    else write(1, child, sizeof child - 1);
}

// The buffer keeps the text, since stdout is no terminal in this test.
void leave_text_in_buffer(void) {
    first = getpid();
    if (atexit(at_exit)) abort();
    printf("this text was in C's buffer\n");
}

void allow_no_more_processes(void) {
    struct rlimit one = {1, 1};
    if (setrlimit(RLIMIT_NPROC, &one)) abort();
}

// A program that is built with this library takes every function of C from it.
int write_byte(int byte) { return putchar(byte); }

void write_buffer(void) { fflush(stdout); }

int main(int count, char **arguments) {
    if (count > 1) {
        // Some of these signals would write a core file, of gigabytes, where the shell allows it.
        struct rlimit none = {0, 0};
        if (setrlimit(RLIMIT_CORE, &none)) abort();
        signal(atoi(arguments[1]), SIG_DFL);
        raise(atoi(arguments[1]));
        return 1;
    }
    struct sigaction pipe;
    sigaction(SIGPIPE, NULL, &pipe);
    printf("descriptors");
    for (int fd = 0; fd < TABLE; fd++) {
        if (fcntl(fd, F_GETFD) >= 0) printf(" %d", fd);
    }
    printf(", blocked %x, SIGPIPE %s", blocked_signals(), pipe.sa_handler == SIG_DFL ? "default" : "not default");
    return 0;
}
