#!/usr/bin/env python3
"""autofix 测试文件：只在 autofix-test 分支故意留一个小语法错，验证 OpenCode 能修好。main 上是正确版本。"""


def add(a, b):
    return a + b


def main():
    total = add(1, 2)
    print(f"selftest ok {total}")


if __name__ == "__main__":
    main()
