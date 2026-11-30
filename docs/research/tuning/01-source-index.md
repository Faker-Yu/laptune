# 来源索引与证据审计

核验日期：2026-10-13。以下是实际读取的正文、官方源码和论文全文的阅读记录。网页可访问、作者声称有效、原始实验数据可复现是三个不同层次。没有把转载、视频标题或搜索摘要当作性能证据。

## 证据口径

- **A**：官方文档、原始理论论文、作者项目源码。代码证明实现方式，不证明实车性能。
- **B**：一手实验含曲线、表格或明确测量；注明原始数据是否公开。
- **C**：作者本人经验、教程或团队报告，缺少可重算数据；只能支持假设和实验设计。
- **L**：未读到相关正文、原始归属不明、无关或重复；不支持可执行规则。
- **H**：本项目设计判断/待验证假设，不计入来源数量。

论文的安全保证、全局最优和少量实验结论必须保留其模型、噪声、初始可行集和实验条件。下表的“日期不详”不是访问日期；版本化文档另保存访问快照。链接到 `raw` 是同一作者/官方源码的正文替代入口。

## 已核验资料的元数据

| ID | 作者/日期 | 来源与读取范围 | 等级 | 对象/控制结构 |
|---|---|---|---|---|
| S03 | ros-controls维护者；访问快照 | [PID源码](https://raw.githubusercontent.com/ros-controls/control_toolbox/master/control_toolbox/src/pid.cpp)，另读同项目pid.hpp | A | ROS，离散PID |
| S04 | SciPy维护者；访问快照 | [differential_evolution全文](https://docs.scipy.org/doc/scipy/reference/generated/scipy.optimize.differential_evolution.html) | A | 有界黑箱优化 |
| S05 | Optuna维护者；访问快照 | [FAQ失败/约束/复现部分](https://optuna.readthedocs.io/en/stable/faq.html) | A | TPE/多目标 |
| S06 | BoTorch维护者；访问快照 | [q-Noisy Constrained EI教程及代码](https://botorch.org/docs/tutorials/closed_loop_botorch_only) | A | 含噪约束BO |
| S07 | NIST/SEMATECH；日期不详 | [随机区组设计全文](https://www.itl.nist.gov/div898/handbook/pri/section3/pri332.htm) | A | 实验设计 |
| S08 | OpenCV维护者；4.x快照 | [Camera Calibration官方教程源码](https://raw.githubusercontent.com/opencv/opencv/4.x/doc/py_tutorials/py_calib3d/py_calibration/py_calibration.markdown) | A | 内参/畸变 |
| S09 | OpenCV维护者；4.x快照 | [Homography官方教程源码](https://raw.githubusercontent.com/opencv/opencv/4.x/doc/tutorials/features2d/homography/homography.markdown) | A | 平面映射 |
| S10 | Sergio Garrido、Alexander Panov；4.x快照 | [ArUco检测教程源码](https://raw.githubusercontent.com/opencv/opencv/4.x/doc/tutorials/objdetect/aruco_detection/aruco_detection.markdown) | A | 标记/位姿 |
| S11 | Tully Foote、Mike Purvis；2010-10-07 | [REP103原文](https://raw.githubusercontent.com/ros-infrastructure/rep/master/rep-0103.rst) | A | SI/坐标约定 |
| S12 | robot_localization维护者；noetic快照 | [Preparing sensor data全文](https://raw.githubusercontent.com/cra-ros-pkg/robot_localization/noetic-devel/doc/preparing_sensor_data.rst) | A | IMU/编码器 |
| S13 | 同项目维护者；noetic快照 | [Configuring全文](https://raw.githubusercontent.com/cra-ros-pkg/robot_localization/noetic-devel/doc/configuring_robot_localization.rst) | A | EKF/相关性 |
| S14 | STMicroelectronics；DS11976 Rev2，2020-11 | [LSM6DSR数据手册全文](https://www.st.com/resource/en/datasheet/lsm6dsr.pdf) | A | 六轴IMU |
| S15 | Oliver J. Woodman；2007-08 | [惯性导航TR696全文](https://www.cl.cam.ac.uk/techreports/UCAM-CL-TR-696.pdf) | A/B | MEMS误差 |
| S16 | ETH ASL/Kalibr维护者；访问快照 | [Camera IMU calibration全文](https://github.com/ethz-asl/kalibr/wiki/camera-imu-calibration) | A | 时空标定 |
| S19 | pySerial维护者；3.5文档 | [API全文](https://pyserial.readthedocs.io/en/latest/pyserial_api.html) | A | 串口/超时 |
| S20 | Dimforge；访问快照 | [Rapier车辆控制器API](https://rapier.rs/javascript3d/classes/DynamicRayCastVehicleController.html) | A | 射线轮模型 |
| S21 | Tayoou；2021-07-31 | [第十六届电磁越野参赛总结全文](https://www.cnblogs.com/Tayoou/p/15257616.html) | C | 电磁，模糊PD |
| S22 | SymPny；2023-07-20 | [小车PID调速全文](https://www.cnblogs.com/SymPny/p/17569311.html) | B | Due/L298N，辨识 |
| S23 | 大龙猫先生；2023-06-08 | [小车PID巡线调节全文](https://www.cnblogs.com/longmaoxiansheng/p/17465663.html) | C | 巡线PID |
| S24 | caipingjiang团队；README日记/访问快照 | [十九届视觉组日记](https://github.com/caipingjiang/smart_car) | C | 视觉任务车 |
| S25 | FredBill1；第17届/仓库快照 | [RT1064_Smartcar README](https://github.com/FredBill1/RT1064_Smartcar) | C | 麦轮视觉车 |
| S27 | lh66969696；2024-10-17，10-18修改 | [摄像头参数设置经验正文](https://blog.csdn.net/lh66969696/article/details/141498336) | C | 安装/曝光 |
| S28 | lh66969696；2024-10-18，11-25修改 | [图像处理迭代正文](https://blog.csdn.net/lh66969696/article/details/142988183) | C | 阈值/边线 |
| S29 | Leo Yang；日期不详 | [Smart Car本人记录](https://leoyang.tech/projects/smart-car/smart-car/) | C | STC32四轮 |
| S31 | 让四轴飞；2015-02-17 | [EEPW串级PID首帖、代码及讨论](https://forum.eepw.com.cn/thread/268670/1) | C | 四轴角度→角速度 |
| S32 | Carry_qing；代码标2021，原发布日期未确认 | [全向驱动算法正文](https://blog.csdn.net/Carry_qing/article/details/120924406) | C | 麦轮/轮速PID |
| S34 | 智能佳机器人；2020-08-10 | [BJROBOT动态调节全文](https://www.cnblogs.com/bjrobot/p/13468514.html) | C | 阿克曼/轮速PID |
| S38 | Sebastian Thrun等；2006 | [Stanley原始论文全文](https://robots.stanford.edu/papers/thrun.stanley05.pdf) | A/B | 定位/路径控制 |
| S39 | Y. Sui、A. Gotovos、J. Burdick、A. Krause；2015 | [Safe Exploration全文](https://proceedings.mlr.press/v37/sui15.pdf) | A/B | SafeOpt |
| S40 | F. Berkenkamp、A. Schoellig、A. Krause；2015预印本/2016 ICRA | [Safe Controller Optimization全文](https://arxiv.org/pdf/1509.01066) | A/B | 四轴GP调参 |
| S41 | A. Marco等；2016 | [Automatic LQR Tuning全文](https://arxiv.org/pdf/1605.01950) | A/B | 机械臂倒杆 |
| S42 | A. Liniger、A. Domahidi、M. Morari；2015论文/2017上传 | [1:43 RC优化竞速全文](https://arxiv.org/pdf/1711.07300) | A/B | NMPC/MPCC |
| S44 | F1TENTH维护者；访问快照 | [Gym README](https://github.com/f1tenth/f1tenth_gym) | A | 竞速仿真 |
| S45 | scikit-learn维护者；访问快照 | [Gaussian Processes全文](https://scikit-learn.org/stable/modules/gaussian_process.html) | A | GP/噪声 |
| S46 | SciPy维护者；访问快照 | [Sobol全文](https://docs.scipy.org/doc/scipy/reference/generated/scipy.stats.qmc.Sobol.html) | A | 覆盖采样 |
| S47 | python-control维护者；访问快照 | [采样系统互联仿真教程](https://python-control.readthedocs.io/en/latest/examples/simulating_discrete_nonlinear.html) | A | 离散/延迟 |
| S50 | bigandstone；2026仓库快照 | [RT1064循迹README](https://github.com/bigandstone/SmartCar-Line-Following-RT1064) | C | 图像+10ms控制 |
| S61 | M. Neumann-Brosig、A. Marco、D. Schwarzmann、S. Trimpe；2018预印本 | [Data-efficient Auto-tuning全文](https://arxiv.org/pdf/1812.06325) | A/B | 节气门BO |
| S64 | Alaye-Dong；日期不详/快照 | [STC32电磁四轮README](https://github.com/Alaye-Dong/ElectroSmartCar_quad) | C | 前舵机后驱 |
| S65 | Alaye-Dong；日期不详/快照 | [电磁三轮调试记录](https://github.com/Alaye-Dong/SmartCar_BST_Epoilt) | C | 差速/增量PI |
| S66 | luoy-oss/郑州轻工业大学队；第19届 | [完全模型组说明](https://github.com/luoy-oss/BaiduEdgeboard) | C | Edgeboard |
| S67 | 武汉理工大学团队/whutddk；2016 | [电轨复盘全文](https://github.com/whutddk/2016_NXP_ChenFeng) | C | 金属传感器/PD |
| S69 | noodles-zip11；日期不详/快照 | [K210反思与版本边界全文](https://github.com/noodles-zip11/STM32-FreeRTOS-K210-SmartCar) | C | 黑线/多ROI |
| S70 | jiayu-here；日期不详/快照 | [STM32/FreeRTOS标定说明](https://github.com/jiayu-here/stm32f103-freertos-smartcar) | C | 差速/里程计 |
| S71 | Dvoid128；2026项目快照 | [3507-skill README](https://github.com/Dvoid128/3507-skill) | C | 电赛知识工具包 |
| S72 | 中国矿业大学北京“地灵殿的装修队”；第17届 | [团队报告全文，重点4/5/7章](https://github.com/FredBill1/RT1064_Smartcar/blob/main/中国矿业大学（北京）_地灵殿的装修队_智能视觉组.pdf) | C | 与S25同项目 |
| S73 | OpenCV维护者；4.x快照 | [ArUco/ChArUco标定源码](https://raw.githubusercontent.com/opencv/opencv/4.x/doc/tutorials/objdetect/aruco_calibration/aruco_calibration.markdown) | A | 角点标定 |
| S74 | Wim Meeussen；2010-10-27 | [REP105原文](https://raw.githubusercontent.com/ros-infrastructure/rep/master/rep-0105.rst) | A | odom/map |
| S77 | Brett Beauregard；PID library 1.2.1 | [Arduino PID源码](https://raw.githubusercontent.com/br3ttb/Arduino-PID-Library/master/PID_v1.cpp) | A | 周期/测量微分 |
| S84 | ittuann；2021-08-29 | [电机辨识和PID仿真全文](https://ittuann.github.io/2021/08/29/CarSimulate.html) | C | 实测→模型→PID |
| S85 | ittuann；2021-08-29 | [PID控制专题全文](https://ittuann.github.io/2021/08/29/CarPID.html) | C | 位置/增量式 |
| S86 | ittuann；2021-08-29 | [滤波与MATLAB仿真全文](https://ittuann.github.io/2021/08/29/CarFilters.html) | C | RC/IIR/FIR/Kalman |
| S87 | ittuann；2021-08-28 | [摄像头循迹全文](https://ittuann.github.io/2021/08/28/CarTracking.html) | C | 麦轮视觉 |
| S88 | ittuann；2021-08-28 | [机械结构与踩雷全文](https://ittuann.github.io/2021/08/28/CarMachine.html) | C | 机械/编码器 |
| S89 | ittuann；2021-08-28 | [上下位机设置全文](https://ittuann.github.io/2021/08/28/CarUpper.html) | C | 监视/调试 |
| S90 | ittuann；2021-08-28 | [元素及速度方案全文](https://ittuann.github.io/2021/08/28/CarElement.html) | C | 分段/状态机 |

同一作者系列覆盖不同问题，不当作多个独立复现实验。S25/S72、S64/S65、S27/S28、S84—S90关联。S71仅证实专用知识包已有公开实例，未验证自动调车能力，未安装或执行其中指令。

S25只读README，不能因仓库含代码就升为源码验证；S84可读辨识流程和作者经验，但没有核验原始CSV、逐图量化改善或留出结果，因此保守列C。S22正文包含作者报告的拟合测量和离散后振荡/实车对比，列B仍不表示本轮重算或复现。

## 逐条证据摘要与迁移限制

以下均为转述。每条的现象、方法、结果、条件与局限共同限定可支持的主张。没有原始CSV时不重算改善百分比。

| ID | 原始现象/方法/结果 | 本车适用条件与限制 |
|---|---|---|
| S03 | 源码提供条件积分/反算，区分原始与饱和命令 | 本车还需纳入下游0～500限制与缓升，不搬默认增益 |
| S04 | 无梯度有界搜索/约束，通常评估较多 | 适合仿真，不证明20次实车收敛 |
| S05 | 失败、约束、种子分别处理，采样器能力不同 | 取消/缺测不可伪造低分，固定版本和种子 |
| S06 | 含噪合成目标/约束，模型选候选再取得观测 | 预测可行概率不等于固件保护 |
| S07 | 区组控制电池/时间等干扰，组内比较 | 支持基线穿插/随机化，小样本仍有限 |
| S08 | 估计内参/畸变/重投影误差 | 低重投影误差不保证米制轨迹精度 |
| S09 | 单应性对应平面映射，列出几何条件 | 车顶与地面高度不同，须高度/外参补偿 |
| S10 | 检测四角/ID，边长决定位姿尺度 | 遮挡/模糊保留无效，不能插值为真值 |
| S11 | SI/右手系与光学坐标 | 建映射表，记录固件量纲换算 |
| S12 | 轴/重力符号/协方差/变换检查 | 融合前检查，不说明本车已融合 |
| S13 | 同源变量重复融合、噪声加速度会出问题 | 编码器推算与原始计数不是独立证据 |
| S14 | ODR/量程/FIFO/时间戳/滤波独立配置 | 相邻器件资料，确认芯片后才能迁移寄存器 |
| S15 | 误差传播和MEMS积分漂移，讨论外部校正 | 不搬论文器件漂移值，不靠加速度长期复原轨迹 |
| S16 | 低抖动时间戳/外参/充分激励 | 俯视相机与车载IMU非刚性共装，不能直接套Kalibr |
| S19 | 超时/缓冲/平台API，无无线吞吐保证 | 波特率之外另测丢包和优先级 |
| S20 | 轮径/悬挂/摩擦/转向/驱动力API | 教学与筛选，摩擦参数不是实车摩擦系数的直接替换 |
| S21 | 模糊PD仍直弯冲突，输入切换不平滑导致出弯问题 | 反例支持先查输入；电感规则表不搬到摄像头 |
| S22 | 阶跃辨识；改50ms离散后振荡、再整定；实车/仿真曲线不同 | 含图无原始CSV，Due PWM不等于本车尺度 |
| S23 | 给口诀和无单位推荐值，绝对化环境鲁棒性 | 作为冲突证据，不采“任何环境”与具体增益 |
| S24 | 换新舵机仍抖，后追到松线；ROI越界导致卡死 | 仓舵机非转向舵机，借排故流程，无对照曲线 |
| S25 | 双核/配套上位机/视觉工程；作者提醒非最优 | 借架构，麦轮任务车不搬路径增益 |
| S27 | 高度/曝光/反光/帧率影响输入；作者说摩托观察需对舵机另测 | 30cm或500fps不是本车推荐值 |
| S28 | 图像代码/阈值监测/迭代，效果为作者观察 | 支持逐层检查，不跨曝光搬阈值 |
| S29 | 本人说明四轮速度PI/方向PD/外设组织，无跑圈原始数据 | 实现说明不能证明优于本车 |
| S31 | 角度环输出角速度目标，内环输出电机量，有代码 | 只借拓扑；汽车横摆受速度/转角影响 |
| S32 | 麦轮逆解/PID，建议上位机记录 | 其周期隐含增益需先换算 |
| S34 | 动态调节与换电机重调，结果为平顺性观察 | 不搬0.1步长或增益 |
| S38 | 横向/航向反馈，补偿时延和车辆效应，有实车实验 | 需要位姿/路径/前轴参考，像素不是这些量 |
| S39 | GP置信区间限制安全集扩展，有前提保证 | 不保证未知故障，核/初始可行集须说明 |
| S40 | 四轴实物GP调参，初始较差控制器改善 | 证明数值优化实物先例，非本车/LLM实证 |
| S41 | 倒杆2/4维LQR，实验计算代价，信息增益选点 | 可借昂贵实验策略，其允许失败条件不搬 |
| S42 | RC轮胎动力学，NMPC/MPCC路径推进，有实车结果 | 平台/定位/轮胎条件不同 |
| S44 | 仿真安装与状态接口 | 本轮未运行或适配本车相机 |
| S45 | GP均值/方差、alpha/WhiteKernel噪声 | 模型不确定性不是因果诊断置信度 |
| S46 | Sobol覆盖与base2平衡性质 | 仿真初筛，不跨实车危险域 |
| S47 | 小步对象/较慢采样/延迟互联仿真 | 渲染率不等于控制周期 |
| S50 | README列图像管线、10ms控制/引脚 | 无可重算跑圈数据，不声称验收通过 |
| S61 | 节气门参数→代价GP，实物与人工标定比较 | 优化有价值先例，改善幅度不能搬到小车 |
| S64 | 四轮前舵机后驱与三轮差速区分 | README不足以证明闭环性能 |
| S65 | 增量PI/限幅/直弯冲突，部分教程引他人 | 所谓P“潜力公式”不是稳定性条件 |
| S66 | 相机调试程序/执行模块 | 可借感知先调，平台不同 |
| S67 | 传感器非线性/机械修复/干扰排查 | “50Hz瓶颈”是当年器件经验，非普遍上限 |
| S69 | 光照/ROI/滤波/前瞻联动，新协议未被下位机集成 | 支持版本匹配；丢线搜索不能覆盖本车STOP规则 |
| S70 | 供电/编码器/轮径轮距/PID标定说明 | 差速里程计不能替代阿克曼模型 |
| S71 | 领域知识/工具链/参考资料拆分 | 只借组织方式，没有本车自动调参实证 |
| S72 | IMU、LADRC、位姿融合/逆透视/上位机分层 | 无可重算循迹指标，麦轮任务不同 |
| S73 | ChArUco角点与局部可见标定 | 具体误差必须在本机测 |
| S74 | odom连续漂移，map外部校正可跳变 | 支持参考系定义，非本车已定位 |
| S77 | Ki乘周期、Kd除周期，测量微分/输出裁剪 | 不代表处理本车全部下游饱和 |
| S84 | 实测输入/速度辨识与仿真整定，讨论迁移 | 图/模型可读，原始数据未核；参数不保证唯一可辨识 |
| S85 | 位置/增量式/改进控制，代码公式 | 审单位和周期后借鉴，不用口诀替代试验 |
| S86 | 滤波方法/仿真，与信号频率相关 | 同时量化噪声降低和延迟增加 |
| S87 | 视觉目标/循迹实践，麦轮结构 | 多点思想可借，本车几何重建 |
| S88 | 机械选择与踩雷 | 借排查，麦轮问题不是本车根因 |
| S89 | 上下位机监视/调试 | 本车无线仍须测吞吐 |
| S90 | 元素与分段速度 | 借速度调度，不引入范围外赛道元素 |

## 未核验、拒绝或去重线索

| 线索 | 入口 | 本次处理 |
|---|---|---|
| L01 | [MathWorks anti-windup](https://www.mathworks.com/help/simulink/slref/anti-windup-control-using-a-pid-controller.html) | 403，改用S03 |
| L02 | [MathWorks multiloop](https://www.mathworks.com/help/control/ug/tuning-multi-loop-control-systems.html) | 403，用已读ControlSoft补充 |
| L03 | [MathWorks discrete PID](https://www.mathworks.com/help/simulink/slref/discretepidcontroller.html) | 403 |
| L04 | [Timesi](https://www.cnblogs.com/Timesi/p/17879376.html) | 404 |
| L05 | [m0_75951272](https://blog.csdn.net/m0_75951272/article/details/140428776) | 404 |
| L06 | [DiscreteWind](https://www.cnblogs.com/DiscreteWind/p/17896650.html) | 404 |
| L07 | [stephen](https://www.cnblogs.com/stephen66666666/p/17532076.html) | 404 |
| L08 | [DarthVictor](https://blog.csdn.net/DarthVictor/article/details/123942542) | 404 |
| L09 | [Lezy_azz](https://blog.csdn.net/Lezy_azz/article/details/138686408) | 404 |
| L10 | [AMobbs附件](https://www.amobbs.com/forum.php?mod=attachment&aid=ODE0MzB8NDFhZGY3MjZ8MTc3NjM3NDU3N3wwfDU0NDY5ODc%3D) | 无法读取/登录限制 |
| L11 | [Pure Pursuit CMU目录](https://www.ri.cmu.edu/publications/implementation-of-the-pure-pursuit-path-tracking-algorithm/) | 目录可读，尝试PDF404 |
| L12 | [F1TENTH lecture12](https://f1tenth-coursekit.readthedocs.io/en/latest/lectures/ModuleD/lecture12.html) | 404 |
| L13 | [古月居](https://www.guyuehome.com/blogs/442608010412287) | 站点壳无正文 |
| L14 | [CTMS PID](https://ctms.engin.umich.edu/CTMS/index.php?example=Introduction&section=ControlPID) | 403 |
| L15 | [Fanuniverse串级教程](https://blog.csdn.net/2401_87359023/article/details/153866497) | 已读但拒用：命令反算角度当反馈/对象混用/缺测量 |
| L16 | [arXiv1603.05550](https://arxiv.org/abs/1603.05550) | 实读为代数几何，排除 |
| L17 | [FBScope](https://github.com/FredBill1/FBScope) | 仅说明，与S25关联 |
| L18 | [xn0126](https://github.com/xn0126/RT1064_Smartcar_2022) | 与S25同源去重 |
| L19 | [XJTU](https://github.com/Jerrysupreme/XJTU-VISON_SMARTCAR_2025) | README简，未读控制实现 |
| L20 | [Vladimirovichi](https://github.com/Vladimirovichi/2025smartcar-race-baidu-RT1064) | 仅目录 |
| L21 | [lizhi98](https://github.com/lizhi98/SmartCar_RT1064) | 仅目录 |
| L22 | [shaun](https://github.com/shaun-bytecode/Smartcar_RT1064) | 仅目录 |
| L23 | [Tiamo](https://github.com/Tiamo-czy/RT1064_smartcar) | 仅目录 |
| L24 | [Jim-cora](https://github.com/Jim-cora/smartcar_rt1064) | 仅目录 |
| L25 | [LanternCX](https://github.com/LanternCX/SmartCar2025-Main) | 结构可见，无实读性能日志 |
| L26 | [Awesome合集](https://github.com/ittuann/Awesome-IntelligentCarRace) | 检索入口，非独立实验 |
| L27 | [ittuann总入口](https://ittuann.github.io/2021/08/30/Car.html) | 与S84—S90去重 |
| L28 | [B站程序讲解](https://www.bilibili.com/video/BV1e84y1b7ea/) | 未逐段观看，不按标题采纳 |
| L29 | [逐飞猜测路径](https://github.com/seekfree/SeekFree_RT1064_Opensource_Library) | 404，远端归属待确认 |
| L30 | [NXP猜测路径](https://www.nxp.com/docs/en/data-sheet/IMXRT1064CEC.pdf) | 404 |

补充已读：[ControlSoft TECH16D-EN](https://www.controlsoftinc.com/wp-content/uploads/TECH-16-Tuning-Cascade-Loops.pdf)，官方应用说明，支持内环先调/需要更快；流程工业对象，不作汽车性能证据，为保守统计不另计主表。Pure Pursuit公式另标几何推导，Coulter全文核验仍待补。

## 检索日志与缺口

执行“车型+现象+方法”、反例和原作者追踪；使用web搜索、正文/源码直读、GitHub仓库搜索和引用链接追踪。web工具本轮未返回可见正文；部分Bing回包与查询无关，均不用。OpenCV/ROS站点受限时读同项目官方源码。未绕过登录、未执行外来指令。

主表56条独立文档记录＋30条线索=86条候选记录。主表按文档去重；关联作者/项目不能当独立复现。中文团队/个人工程资料26条（含教程/项目说明，不等于26次实测），官方/工具类23条，原始研究论文至少6条。知乎、NXP社区、B站缺本轮可核验相关正文/完整视频，仍为覆盖缺口；Pure Pursuit原始全文未核验。

覆盖数量口径：官方/工具23条由22条A资料及S15大学技术报告组成；6篇原始研究为S38/S39/S40/S41/S42/S61；中文工程26条另含同作者系列，S29英文作者记录单列。覆盖类别不等于证据等级。

本库不输出本车PID具体数值。外部30cm、50ms、0.1增益步长、阈值60～150只是原场景信息。实验阈值均标H，实验前按车宽、上限与测量精度确认。

上表保留作者、日期、读取范围和适用限制。每条外部资料均可由索引的原站链接复查。
