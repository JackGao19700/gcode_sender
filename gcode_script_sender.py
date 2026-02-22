#! .venv\scripts\python.exe
"""
G-code发送器 - 支持GRBL协议的串口发送程序
增加伪指令支持：;%开头的指令
"""

import serial
import re
import time

from typing import Optional, Dict, Any, List, Tuple,Union,Callable
from enum import IntEnum,Enum

from gcode_util import SEPERATOR_NUM,PREFIX_LEVEL1,PREFIX_LEVEL2
from gcode_util import PseudoInstructionError
from gcode_script_parser import PseudoInstructionProcessor

class EXEStatus(IntEnum):
    GRBL_OK = 0
    GRBL_ERROR = 1
    GRBL_INFORMATION = 2
    SYS_TIMEOUT = 3
    SYS_INTERRUPT = 4
    SYS_EXCEPTION = 6

class GRBLGCodeType(Enum):
    REALTIME_COMMAND = "real_time"
    SYSTEM_COMMAND = "system"
    GCODE_COMMAND = "gcode"
    INVALID_COMMAND = "invalid"

class GRBLGCodeValidator:
    """GRBL格式G代码验证器"""
    # GRBL实时命令字符
    REALTIME_COMMANDS = {
        '~': 'resume',          # 恢复执行
        '!': 'feed_hold',       # 进给保持
        '?': 'status_report',   # 状态报告
        '\x18': 'soft_reset',   # Ctrl-X 软件复位
        '\x19': 'safety_door',  # 安全门
    }

    # GRBL系统命令模式
    SYSTEM_COMMAND_PATTERNS = [
        # 基础命令
        (r'^\$\$?$', 'help'),           # $$ 或 $
        (r'^\$#$', 'parameters'),       # $#
        (r'^\$G$', 'gcode_state'),      # $G
        (r'^\$I$', 'build_info'),       # $I
        (r'^\$N$', 'startup_lines'),    # $N
        (r'^\$C$', 'check_mode'),       # $C
        (r'^\$X$', 'unlock'),           # $X
        (r'^\$SLP$', 'sleep'),          # $SLP
        (r'^\$D$', 'debug'),            # $D

        # 带参数命令
        (r'^\$(\d{1,3})=([-+]?\d*\.?\d+)$', 'set_setting'),     # $x=val
        (r'^\$N([0-2])=(.*)$', 'set_startup'),                  # $Nx=line
        (r'^\$J=(.*)$', 'jog'),                                 # $J=line
        (r'^\$D=([-+]?\d*\.?\d+)$', 'debug_set'),               # $D=angle

        # 回零命令
        (r'^\$H$', 'home_all'),     # $H
        (r'^\$H[Xx]$', 'home_x'),   # $HX
        (r'^\$H[Yy]$', 'home_y'),   # $HY
        (r'^\$H[Zz]$', 'home_z'),   # $HZ
    ]

    # G代码格式正则 - 这才是核心！
    # 格式: 可选的G/M开头，后面跟整数，然后可选的XYZIJKFPST等参数（字母+数字）

    # 数字格式：允许整数、小数、小数点结尾、0开头
    # 匹配: 1, 1.0, 1., .1, -1, -1.0, -1., -.1, +1, 01, 00 等所有合法格式
    NUMBER_PATTERN = r'-?(?:0|[1-9]\d*)?(?:\.\d*)?(?:[eE][+-]?\d+)?'
    # G代码格式正则 - 修正版，支持 x-1. 这样的格式
    GCODE_PATTERN = re.compile(
        r'^'  # 开头
        r'(?:[GM]\d+)?'                                 # 可选的G/M命令（整数）
        r'(?:\s+[XYZIJKFSTP]' + NUMBER_PATTERN + r')*'  # 0个或多个参数
        r'\s*$'                                         # 结尾空白
    )

    # G/M命令必须为整数（不允许小数）
    GCODE_COMMAND_PATTERN = re.compile(r'^[GM]\d+$')

    # 参数格式：字母 + 数字（支持各种数字格式）
    PARAM_PATTERN = re.compile(r'^[XYZIJKFSTP]' + NUMBER_PATTERN + r'$')

    def __init__(self):
        pass

    def get_gcode_type(self, gcode_str: str) -> GRBLGCodeType:
        """
        判断G代码字符串的类型
        Args:
            gcode_str: 输入的G代码字符串（可能包含注释）
        Returns:
            GRBLGCodeType: 命令类型
        """
        if not gcode_str or not isinstance(gcode_str, str):
            return GRBLGCodeType.INVALID_COMMAND

        # 去除首尾空白
        line = gcode_str.strip()
        if not line:
            return GRBLGCodeType.INVALID_COMMAND

        # 检查是否是实时命令（单字符）
        if len(line) == 1 and line in self.REALTIME_COMMANDS:
            return GRBLGCodeType.REALTIME_COMMAND

        # 检查是否是系统命令（以$开头）
        if line.startswith('$'):
            if self._is_valid_system_command(line):
                return GRBLGCodeType.SYSTEM_COMMAND
            return GRBLGCodeType.INVALID_COMMAND

        # 检查是否是G代码
        # 移除注释后验证
        clean_line = line.split(';')[0].strip()
        if clean_line and self.GCODE_PATTERN.match(clean_line):
            return GRBLGCodeType.GCODE_COMMAND

        return GRBLGCodeType.INVALID_COMMAND

    def _is_valid_system_command(self, line: str) -> bool:
        """
        验证是否为有效的系统命令
        """
        for pattern, _ in self.SYSTEM_COMMAND_PATTERNS:
            if re.match(pattern, line):
                return True
        return False

class GCodeSender:
    def __init__(self, scriptProcessor:PseudoInstructionProcessor,port: str, baudrate: int = 115200,  verbose: bool = False):
        """
        初始化G-code发送器
        Args:
            port: 串口端口
            baudrate: 波特率
            verbose: 是否打印详细信息
        """
        self.verbose = verbose

        self.line_count = 0
        self.error_count = 0
        self.stop_requested = False

        self.pseudo_processor = scriptProcessor

        self.port = port
        self.baudrate = baudrate
        self.serial_conn: Optional[serial.Serial] = None

    def connect(self) -> bool:
        """连接到串口"""
        try:
            self.serial_conn = serial.Serial(
                port=self.port,
                baudrate=self.baudrate,
                timeout=1,
                write_timeout=1
            )
            print(f"成功连接到 {self.port} @ {self.baudrate} baud")

            # 清空缓冲区
            time.sleep(2)
            self.serial_conn.reset_input_buffer()
            self.serial_conn.reset_output_buffer()

            # 检查GRBL是否响应
            self.serial_conn.write(b"\r")
            time.sleep(2)
            while self.serial_conn.in_waiting:
                response = self.serial_conn.readline().decode('utf-8', errors='ignore').strip()
                if response:
                    print(f"GRBL响应: {response}")

            return True

        except serial.SerialException as e:
            print(f"无法连接到 {self.port}: {e}")
            return False

    def disconnect(self):
        """断开串口连接"""
        if self.serial_conn and self.serial_conn.is_open:
            self.serial_conn.close()
            print("连接已关闭")
    def is_connectin_avaible(self) -> bool:
        return self.serial_conn and self.serial_conn.is_open

    def send_gcode_to_mcu(self, gcode: str)->bool:
        """发送G代码并等待响应"""
        try:
            cmd = (gcode + '\n').encode('utf-8')
            self.serial_conn.write(cmd)
            return True
        except serial.SerialTimeoutException:
            print(f"  ⚠️ 发送超时")
            return False
        except Exception as e:
            print(f"  ⚠️ 发送错误: {e}")
            return False

    def send_gcode_file(self, filename: str):
        """
        发送G-code文件，支持伪指令
        Args:
            filename: G-code文件路径
        """
        if not self.is_connectin_avaible():
            print("错误: 未连接到串口")
            return

        # 读取文件
        try:
            with open(filename, 'r', encoding='utf-8') as f:
                lines = f.readlines()
        except FileNotFoundError:
            print(f"错误: 文件 '{filename}' 不存在")
            return
        except Exception as e:
            print(f"错误: 无法读取文件 - {e}")
            return

        total_lines = len(lines)
        print(f"开始处理 {total_lines} 行G-code...")

        # 重置伪指令处理器
        self.line_count = 0
        self.error_count = 0

        # 预处理：解析所有行
        print("预处理伪指令...")
        try:
            processed_lines = self.pseudo_processor.process(lines)
        except PseudoInstructionError as e:
            print(f"预处理错误: {e}")
            return

        print(f"预处理完成，生成 {len(processed_lines)} 行有效代码")
        print("=" * SEPERATOR_NUM)

        # 执行主循环
        for line_num,gcode_str in  self.pseudo_processor:
            if self.stop_requested:
                print("⚠️ 用户中断发送")
                break

            #print(f"gcode_line:#{current_line.line_num} type<{current_line.line_type}> content<{current_line.original_content}>")

            # 显示当前进度
            current_line = processed_lines[line_num]
            display_content = str(current_line.original_content)
            if len(display_content) > 50:
                display_content = display_content[:50] + "..."
            print(f"处理 [{line_num + 1:d}/{total_lines}]-<{current_line.line_type.value}>: {display_content},",end="")
            try:
                # 发送G代码
                print(f"执行实际gcode为: {gcode_str}")
                if self.send_gcode_to_mcu(gcode_str):
                    self.line_count += 1

                    ret, msg = self.wait_for_response()
                    if ret in [EXEStatus.GRBL_ERROR, EXEStatus.GRBL_OK, EXEStatus.GRBL_INFORMATION]:
                        if self.verbose:
                            mul_lines = msg.splitlines()
                            display_msg = [PREFIX_LEVEL2 + l for l in mul_lines[1:]]
                            display_msg.insert(0, mul_lines[0])
                            display_msg = "\n".join(display_msg)
                            print(f"{PREFIX_LEVEL1}#{line_num + 1}:收到确认\n{display_msg}")
                        else:
                            print(f"{PREFIX_LEVEL1}#{line_num + 1}:收到确认")
                    else:
                        print(f"{PREFIX_LEVEL1}#{line_num + 1}:未收到确认")
                        self.error_count += 1
            except Exception as e:
                print(f"{PREFIX_LEVEL1}发送错误: {e}")
                self.error_count += 1

            # 流控
            time.sleep(0.01)

        print("=" * SEPERATOR_NUM)
        print(f"发送完成: 成功 {self.line_count} 行, 错误 {self.error_count} 行")

        # 发送完成命令
        if not self.stop_requested:
            print("发送完成，等待GRBL处理...")
            self.send_gcode_to_mcu(b"\r")
            time.sleep(1)

    def wait_for_response(self, timeout: float = 0) -> Tuple[EXEStatus, str]:
        """
        非阻塞方式等待响应 - 支持多行响应
        """
        start_time = time.time()
        response_buffer = ""
        line_buffer = ""
        line_count = 0
        found_final = False

        # 设置为非阻塞模式
        self.serial_conn.timeout = 0

        if self.verbose:
            timeout_str = "无限" if timeout == 0 else f"{timeout}秒"
            print(f"{PREFIX_LEVEL1}等待Grbl响应（超时:{timeout_str})")

        try:
            while not found_final:
                # 检查总超时
                if timeout > 0 and (time.time() - start_time > timeout):
                    elapsed = time.time() - start_time
                    if line_buffer:  # 保存未完成的行
                        response_buffer += f"INCOMPLETE: {line_buffer}\n"
                    if self.verbose:
                        print(f"{PREFIX_LEVEL1}等待OK超时 ({elapsed:.2f}/{timeout}秒)")
                        if response_buffer:
                            print(f"{PREFIX_LEVEL1}已收到的响应 ({line_count}行):\n{response_buffer}")
                    return EXEStatus.SYS_TIMEOUT, response_buffer

                if self.stop_requested:
                    return EXEStatus.SYS_INTERRUPT, response_buffer

                # 读取所有可用数据
                if self.serial_conn.in_waiting > 0:
                    data = self.serial_conn.read(self.serial_conn.in_waiting)

                    try:
                        text = data.decode('utf-8')
                    except UnicodeDecodeError:
                        text = data.decode('utf-8', errors='ignore')

                    # 处理每个字符，构建行
                    for char in text:
                        line_buffer += char

                        if char == '\n':  # 遇到换行符，完成一行
                            line = line_buffer.strip()
                            line_buffer = ""

                            if line:
                                line_count += 1
                                response_buffer += line + "\n"

                                if self.verbose:
                                    print(f"{PREFIX_LEVEL1}收到 [{line_count}]: {line}")

                                # 检查是否是最终响应
                                lower_line = line.lower()
                                if lower_line.startswith('ok'):
                                    if self.verbose:
                                        elapsed = time.time() - start_time
                                        print(f"{PREFIX_LEVEL1}✓ 收到最终OK (共{line_count}行, 等待时间: {elapsed:.3f}秒)")
                                    return EXEStatus.GRBL_OK, response_buffer

                                elif lower_line.startswith('error'):
                                    if self.verbose:
                                        print(f"{PREFIX_LEVEL1}⚠️ 收到最终错误: {line} (共{line_count}行)")
                                    return EXEStatus.GRBL_ERROR, response_buffer

                # 小延时，避免CPU占用过高
                time.sleep(0.01)

        except Exception as e:
            error_msg = f"读取错误: {e}"
            print(f"{PREFIX_LEVEL1}⚠️ {error_msg}")
            return EXEStatus.SYS_EXCEPTION, response_buffer + f"\nERROR: {error_msg}"

class DryRunSender:
    def __init__(self,scriptProcessor:PseudoInstructionProcessor,verbose: bool = False):
        self.stop_requested = False
        self.verbose = verbose
        self.pseudo_processor = scriptProcessor

    def send_gcode_file(self, filename: str):
        """
        发送G-code文件，支持伪指令
        Args:
            filename: G-code文件路径
        """
        # 读取文件
        try:
            with open(filename, 'r', encoding='utf-8') as f:
                lines = f.readlines()
        except FileNotFoundError:
            print(f"错误: 文件 '{filename}' 不存在")
            return
        except Exception as e:
            print(f"错误: 无法读取文件 - {e}")
            return

        total_lines = len(lines)
        print(f"开始处理 {total_lines} 行G-code...")

        # 预处理：解析所有行
        print("预处理伪指令...")
        try:
            processed_lines = self.pseudo_processor.process(lines)
        except PseudoInstructionError as e:
            print(f"预处理错误: {e}")
            return

        print(f"预处理完成，生成 {len(processed_lines)} 行有效代码")
        print("=" * SEPERATOR_NUM)

        gcodeValiator = GRBLGCodeValidator()
        # 执行主循环
        gcode_line_executed = 0
        for line_num,gcode_str in  self.pseudo_processor:
            current_line = processed_lines[line_num]
            # print(f"    line#:{current_line.line_num}")
            # print(f"    type:{current_line.line_type}")
            # print(f"    content:<{current_line.original_content}>")

            # 显示当前进度
            if gcodeValiator.get_gcode_type(gcode_str)==GRBLGCodeType.INVALID_COMMAND:
                raise PseudoInstructionError(f"Error:Line#{current_line.line_num}无效Gcode代码{gcode_str}")

            print(f"Sending content:<{gcode_str}>")
            gcode_line_executed += 1


        print("=" * SEPERATOR_NUM)
        print(f"总共执行 {gcode_line_executed}行gcode代码.")
