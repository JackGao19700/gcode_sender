import time
from gcode_util import PREFIX_LEVEL1

class myFunsExample:
    def jackfun(self,a,b,c):
        print(f"{PREFIX_LEVEL1}a+b+c is {a+b+c}")

    def sleep(self,ms:int):
        """执行sleep指令"""
        sleep_until = time.time() + ms / 1000.0
        while time.time() < sleep_until:
            time.sleep(0.01)
