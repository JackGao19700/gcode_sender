User Guide for a G-Code Transmitter with Pseudo-Instructions

===============

Overview
-- This is a powerful G-Code transmitter designed specifically for CNC devices supporting GRBL firmware. It not only supports standard G-Code transmission but also provides a robust pseudo-instruction system, allowing control logic to be embedded in G-Code files to implement advanced functions such as loops, conditional statements, and variable manipulation.

Key Features

----
### 1. **Complete GRBL Protocol Support**

* Real-time commands (`~`, `!`, `?`, Ctrl-X)
* System commands (`$`, `$$`, `$#`, `$G`, `$I`, `$N`, `$X`, `$H` etc.)
* Standard G-Code commands
* Automatically waits for `ok` response for flow control

### 2. **Powerful Pseudo-Instruction System**
Pseudo-instructions begin with `@` and can be embedded in G-Code files, providing programming capabilities:

#### Variable Operations

```text
@var count = 0
@var total = 100
@var result = a * b + 10
```

#### Loop Control

```text
@for i in range(5)
   G91 G1 X10 F1000
@next i
@for item in [10,20,30,40]
   G91 G1 X@item F1000 ;@item is a variable reference syntax
@next item
```

#### Conditional Judgment

```text
@if count > 5 goto end
@if flag == true total = 100
@if mode == 1 m114 x@x_pos y@y_pos ;@x_pos, @y_pos are variable references
```

#### Jump Control

```text
@label start
G91 G1 X10 F1000
@var count = count + 1
@if count < 10 goto start
```

#### Function Call

```text
@sleep(500) ; Delay 500ms
@log("Current position:", x) ; Custom log function
@calculate(a, b, '+'); Custom calculation function
```
#### Variable substitution in G-Code
```text
G1 X@x_pos Y@y_pos Z@z_pos F@speed ; @x_pos, @y_pos, @z_pos, @speed are variable references
M114 X@(pos_x) Y@(pos_y) ; Supports complex expressions
G0 X@(i*2+offset) Y@(j*3-5)
```

### 3. **Intelligent preprocessing**
* Automatically collect tags and establish jump maps
* Establish for-next loop correspondences
* Parse variable expressions in G-Code
* Verify syntax correctness

### 4. **Secure execution environment**
* Restrict `eval` to only access secure modules
* Provide custom function interfaces
* Detailed error messages

Installation
--
### Dependency Installation

```bash
pip install pyserial
```

Quick Start

----
### 1. Basic Usage

```python
from gcode_main import PseudoInstructionProcessor, GCodeSender

# Create processor
processor = PseudoInstructionProcessor()

# Create sender
sender = GCodeSender(
scriptProcessor=processor,
port='COM3', # Windows serial port
# port='/dev/ttyUSB0', # Linux serial port
baudrate=115200,
verbose=True
)
# Connect device
if sender.connect():
# Send G-Code file
sender.send_gcode_file('example.gcode')
sender.disconnect()

```

### 2. Command Line Usage

```bash
# List available serial ports
python gcode_main.py --list-ports

# Send G-Code file
python gcode_main.py -p COM3 example.gcode

# Verbose mode
python gcode_main.py -p COM3 -v example.gcode

# Specify baud rate
python gcode_main.py -p COM3 -b 115200 example.gcode

# dryrun, ignore -p and -b parameters, do not connect to the MCU, only view the actual gcode code in the gcode scripts file
python gcode_main.py example.gcode --dryrun
```

Detailed explanation of pseudo-instructions

-------

### @var - Variable definition
Defines and assigns values ​​to variables, supports any Python expression.

```text
@var count = 0
@var total = 100 * 2
@var name = "part_" + str(index)
@var result = math.sqrt(a*a + b*b)
```

### @for / @next - Loops
Supports looping over any iterable object.

```text
@var count = 0
@var total = 100 * 2
@var name = "part_" + str(index)
@var result = math.sqrt(a*a + b*b)
```text

### @for / @next - Loops
Supports looping over any iterable object.

```text
@var result = math.sqrt(a*a + b*b)
```text

### @for / @next - Loops
Supports looping over any iterable object.
```text
; Loop through a number range
@for i in range(10)
   G91 G1 X10 F1000
@next i

; Loop through a list
@for value in [10, 20, 30, 40]
   G91 G1 X{value} F1000
@next value

; Loop through a dictionary
@for key in {'x':100, 'y':200}.keys()
   G91 G1 {key}10 F1000
@next key
```

### @if - Conditional statements

Three formats:
1. Conditional jump: `@if condition goto label`
2. Conditional assignment: `@if condition var = expression`
3. Conditional G-Code: `@if condition gcode`

```text
; Conditional jump
@if count > 5 goto end

; Conditional assignment
@if x < 10 offset = x * 2 + 5

@if flag == true result = data[i] * factor
; Condition G-Code

@if mode == 1 g0 x@target_x y@target_y
@if status == "home" m114 x@pos y@pos
```

### @goto - Unconditional jump
Jumps to the specified label or line number.

```text
@label start
G91 G1 X10 F1000
@var i = i + 1
@if i < 10 goto start
@goto end
; ... The code in between is skipped
@label end
```

### @label - Label definition
Defines the jump target.

```text
@label start
@label loop_begin
@label end_program
```

### @function - Function call
Calls a custom function (function implementation required).

```text
@sleep(500); Delay for 500ms
@log("Count:", i); Output log
@calculate(a, b, '+'); Custom calculation
```

Custom function

----- You can provide a custom function implementation:

```python
class MyFunctions:
  def sleep(self, ms):
      ""Delay function"""
      import time
      time.sleep(ms / 1000)

  def log(self, *args):
      ""Log function"""
      print("[LOG]", *args)

  def calculate(self, a, b, op):
      ""Calculation function"""
      if op == '+': return a + b
      if op == '-': return a - b
      if op == '*': return a * b
      if op == '/': return a / b

# Using custom function
processor = PseudoInstructionProcessor(funs_implementation=MyFunctions())
```

Complete Example
----
### example.gcode

```text
; Initialize variables
@var count = 0
@var total = 0
@var positions = [10, 20, 30, 40, 50]

$H ; Return to zero
G90 ; Set absolute coordinate mode

; Loop through each position
@label loop_start
@for pos in positions
    ; Move to the specified position
    G1 X{pos} Y{pos} Z-10 F1000
    ; Count
    @var count = count + 1
    @var total = total + pos
    ; Conditional judgment - Log
    @if pos > 30 log("Large displacement:", pos)
    
    ; Delay
    @sleep(200)
@next pos

; Output Results
@log("Total counts:", count)
@log("Total displacement:", total)

; Return to origin
G90 G1 X0 Y0 Z0 F2000

; Done
M2
```

Variable Substitution Syntax

------

There are two ways to use variables in G-Code:

### Simple Variable Substitution

```text
G1 X@x_pos Y@y_pos
M114 X@current_x
```

### Complex Expression Substitution (using brackets)

```text
G1 X@(i*2 + offset) Y@(j*3 - 5)
M114 X@(pos_x + 10) Y@(pos_y * factor)
```

Error Handling

----
The program will report various errors in detail:

* **Syntax Error**: Incorrect pseudo-instruction format
* **Variable Error**: Undefined variable, incorrect type
* **Loop Error**: For-next mismatch * **Tag Error**: Undefined tag
* **Expression Error**: Python expression evaluation error
When an error occurs, you can choose to continue or abort sending.

Command Line Arguments
-----
<div class="ds-scroll-area _1210dd7 c03cafe9"><div class="ds-scroll-area__gutters" style="position: sticky; top: 0px; left: 0px; right: 0px; height: 0px; --container-height: 231px;">
<div class="ds-scroll-area__horizontal-gutter" style="left: 0px; right: 0px; display: block; top: calc(var(--container-height) - 14px); height: 10px;">
<div class="ds-scroll-area__horizontal-bar" style="display: none;"></div></div>
<div class="ds-scroll-area__vertical-gutter" style="right: 0px; top: 8px; bottom: calc(0px - var(--container-height) + 8px); width: 10px;"><div class="ds-scroll-area__vertical-bar" style="display: none;"></div></div></div><table><thead><tr><th><span>参数</span></th><th><span>说明</span></th></tr></thead><tbody><tr><td><code>-p, --port</code></td><td><span>串口号 (例如: COM3, /dev/ttyUSB0)</span></td></tr><tr><td><code>-b, --baudrate</code></td><td><span>波特率 (默认: 115200)</span></td></tr><tr><td><code>-v, --verbose</code></td><td><span>显示详细信息</span></td></tr><tr><td><code>--list-ports</code></td><td><span>列出可用的串口</span></td></tr></tbody></table></div>



Important Notes
---- 
1. **Serial Port Permissions:** On Linux, you may need to use `sudo` or join the `dialout` group.
2. **Pseudo-instructions Must Be on Independent Lines:** Must begin with `@` and cannot be on the same line as G-Code.
3. **Variable Scope:** Variables are valid throughout the entire file.
4. **Security Restrictions:** `eval` only allows access to secure modules (math, time, os, random).
5. **Nested Loops:** Multiple levels of nested loops are supported.
6. **Comments:** Comments starting with `;` are supported.

License
---
GPLv3