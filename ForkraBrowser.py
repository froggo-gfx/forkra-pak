"""Entry point of the browser build: see FontraPak.spec."""

import multiprocessing

from FontraPakMain import browserMain

if __name__ == "__main__":
    multiprocessing.freeze_support()
    browserMain()
