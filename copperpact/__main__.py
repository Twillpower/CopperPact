"""源码入口与打包入口共用同一个退出码。"""

from .cli import main

if __name__ == "__main__":
    raise SystemExit(main())
