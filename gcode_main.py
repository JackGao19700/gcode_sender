import argparse
import serial
import serial.tools.list_ports

from gcode_util import PseudoInstructionError
from gcode_script_parser import PseudoInstructionProcessor
from customize_fun_example import myFunsExample
from gcode_script_sender import DryRunSender,GCodeSender

def list_serial_ports():
    """列出可用的串口"""
    ports = serial.tools.list_ports.comports()
    if ports:
        print("可用的串口:")
        for port in ports:
            print(f"  {port.device} - {port.description}")
    else:
        print("未找到可用的串口")
    return ports

def dryRun(gcode_file:str,scriptProcessor:PseudoInstructionProcessor,verbose=False):
    try:
        sender = DryRunSender(scriptProcessor, verbose=verbose)
        # 发送G-code
        sender.send_gcode_file(filename=gcode_file)
    except KeyboardInterrupt:
        print("\n\n⚠️ 收到中断信号")
        sender.stop_requested = True
    except Exception as e:
        print(f"\n\n⚠️ 发送错误:{e}")

def sendGcode2MCU(gcode_file:str,
                  scriptProcessor:PseudoInstructionProcessor,
                  port: str,
                  baudrate: int = 115200,
                  verbose: bool = False):
    if not port:
        # 如果没有指定端口，尝试自动检测
        ports = list_serial_ports()
        if not ports:
            print("错误: 未找到串口，请使用 -p 参数指定")
        return

        # 自动选择第一个可用的串口
        port = ports[0].device
        print(f"自动选择串口: {port}")

    # 创建发送器
    sender = GCodeSender(
        scriptProcessor=scriptProcessor,
        port=port,
        baudrate=baudrate,
        verbose=verbose
    )

    try:
        # 连接
        if not sender.connect():
            return

        # 发送G-code
        sender.send_gcode_file(filename=gcode_file)

    except KeyboardInterrupt:
        print("\n\n⚠️ 收到中断信号")
        sender.stop_requested = True

    finally:
        sender.disconnect()

def main():
    parser = argparse.ArgumentParser(
        description='G-code发送器 - 支持GRBL协议和伪指令',
        formatter_class=argparse.RawDescriptionHelpFormatter,
        epilog="""
伪指令支持 (以@开头):
  @var name=expr        - 定义变量，支持Python表达式
  @for i in range(100)  - for循环
  @next i               - for循环结束
  @sleep(ms)            - 等待指定毫秒
  @label name           - 定义标签
  @goto name/行号       - 跳转到标签或行号
  @if condition goto name - 条件跳转. 其中condition可以使用@expression
  @if condition varname=expr - 条件赋值
  @if condition g1 x@var_name y@expression - 直接gcode代码，其中可以是@expresion进行字符串代换
  @fun_name(param1,param2...)  - 直接函数调用，如果返回字符串，将直接作为gcode代码

示例:
@for j in range(1)
    @for i in range(0,360,45)
      @if i%10==0 M@i
      G1 x-@i y-@i
      G1 x-@i y@i
      G1 x@i y@i
      G1 x@i y-@i
      G1 X0 Y0
      @sleep(@i*2)
    @next i
@next j
        """
    )

    parser.add_argument('gcode_file', nargs='?', help='G-code文件路径')
    parser.add_argument('-d', '--dryrun', action='store_true', default=False,help='dry run only')
    parser.add_argument('-p', '--port', help='串口号 (例如: COM3, /dev/ttyUSB0)')
    parser.add_argument('-b', '--baudrate', type=int, default=115200,help='波特率 (默认: 115200)')
    parser.add_argument('-v', '--verbose', action='store_true', default=False, help='显示详细信息')
    parser.add_argument('--list-ports', action='store_true', default=False, help='列出可用的串口')

    args = parser.parse_args()

    # 如果只是列出串口
    if args.list_ports:
        list_serial_ports()
        return

    # 检查必要参数
    if not args.gcode_file:
        parser.error("需要指定G-code文件")

    scriptProcessor = PseudoInstructionProcessor(myFunsExample(),verbose=args.verbose)
    if args.dryrun:
        dryRun(args.gcode_file,scriptProcessor,verbose=args.verbose)
    else:
        sendGcode2MCU(args.gcode_file,scriptProcessor,args.port,args.baudrate,args.verbose)

if __name__ == "__main__":
    main()