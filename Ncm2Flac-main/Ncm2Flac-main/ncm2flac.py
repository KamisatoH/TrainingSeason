# 依赖pycrypto库
import binascii
import struct
import base64
import json
import os,sys
from Crypto.Cipher import AES
#  此程序用于将网易云音乐的.ncm格式的音乐转换为.flac格式
from concurrent.futures import ThreadPoolExecutor
import time
import numpy as np
import shutil
from mutagen.flac import FLAC, Picture
from mutagen.mp3 import MP3
from mutagen.id3 import ID3, APIC
from mutagen.easyid3 import EasyID3
from PIL import Image
import io
import subprocess
import tempfile

def process_chunk(chunk, key_box, curThread):
    #print("线程"+str(curThread)+"正在处理数据块")
    chunk = np.frombuffer(chunk, dtype=np.uint8)
    i = np.arange(1, len(chunk) + 1) & 0xff
    j = key_box[i] + key_box[(key_box[i] + i) & 0xff]
    chunk ^= key_box[j & 0xff]
    #print("线程"+str(curThread)+"处理数据块完成")
    return chunk.tobytes()

def dump(oriPath, tarPath, include_image=False):
    """
    转换.ncm文件为.flac格式
    :param oriPath: 源文件路径
    :param tarPath: 目标文件夹路径
    :param include_image: 是否包含封面图片，默认False
    """
    print("正在处理"+oriPath+"...")
    core_key = binascii.a2b_hex("687A4852416D736F356B496E62617857")
    meta_key = binascii.a2b_hex("2331346C6A6B5F215C5D2630553C2728")
    unpad = lambda s: s[0:-(s[-1] if type(s[-1]) == int else ord(s[-1]))]
    f = open(oriPath, 'rb')
    header = f.read(8)
    strHeader = binascii.b2a_hex(header)
    needDecode = False
    if strHeader == b'4354454e4644414d':
        needDecode = True
    elif strHeader == b'664c614300000022': #狗屎网易云音乐的ncm格式竟然有flac头
        print("文件已经是flac格式") 
        file_path = f.name
        base_name, ext = os.path.splitext(os.path.basename(file_path))
        new_file_name = base_name + '.flac'
        new_file_path = os.path.join(tarPath, new_file_name)
        shutil.copy(file_path, new_file_path)
        return

    f.seek(2, 1)
    key_length = f.read(4)
    key_length = struct.unpack('<I', bytes(key_length))[0]
    key_data = f.read(key_length)
    key_data_array = bytearray(key_data)
    for i in range(0, len(key_data_array)): key_data_array[i] ^= 0x64
    key_data = bytes(key_data_array)
    cryptor = AES.new(core_key, AES.MODE_ECB)
    key_data = unpad(cryptor.decrypt(key_data))[17:]
    key_length = len(key_data)
    key_data = bytearray(key_data)
    key_box = bytearray(range(256))
    c = 0
    last_byte = 0
    key_offset = 0
    for i in range(256):
        swap = key_box[i]
        c = (swap + last_byte + key_data[key_offset]) & 0xff
        key_offset += 1
        if key_offset >= key_length: key_offset = 0
        key_box[i] = key_box[c]
        key_box[c] = swap
        last_byte = c
    meta_length = f.read(4)
    meta_length = struct.unpack('<I', bytes(meta_length))[0]
    meta_data = f.read(meta_length)
    meta_data_array = bytearray(meta_data)
    for i in range(0, len(meta_data_array)): meta_data_array[i] ^= 0x63
    meta_data = bytes(meta_data_array)
    meta_data = base64.b64decode(meta_data[22:])
    cryptor = AES.new(meta_key, AES.MODE_ECB)
    meta_data = unpad(cryptor.decrypt(meta_data)).decode('utf-8')[6:]
    meta_data = json.loads(meta_data)
    crc32 = f.read(4)
    crc32 = struct.unpack('<I', bytes(crc32))[0]
    f.seek(5, 1)
    image_size = f.read(4)
    image_size = struct.unpack('<I', bytes(image_size))[0]
    image_data = f.read(image_size)
    illegal_chars = ['<', '>', ':', '"', '/', '\\', '|', '?', '*']
    
    file_path = f.name
    base_name, ext = os.path.splitext(os.path.basename(file_path))
    original_format = meta_data.get('format', 'flac')
    
    # 先解密/读取音频数据到内存
    chunk = bytearray()
    result = bytearray()

    if needDecode:
        curThread = 0
        key_box = np.array(key_box, dtype=np.uint8)

        with ThreadPoolExecutor() as executor:
            futures = []
            while True:
                chunk = bytearray(f.read(0xA00000))
                if not chunk:
                    break
                
                curThread += 1
                future = executor.submit(process_chunk, chunk, key_box, curThread)
                futures.append(future)
        
        for future in futures:
            chunk = future.result()
            result.extend(chunk)
        print("解密完成")
    else:
        result = bytearray(f.read())
    
    # 检测实际音频格式（使用解密后的数据）
    detected_format = detect_audio_format(result)
    
    # 优先使用检测到的格式，如果检测失败则使用元数据中的格式
    if detected_format != "unknown":
        source_format = detected_format
        print(f"检测到音频格式：{detected_format}")
    else:
        source_format = original_format
        print(f"无法检测格式，使用元数据格式：{original_format}")
    
    # 如果检测格式与元数据不一致，给出提示
    if detected_format != "unknown" and detected_format != original_format:
        print(f"注意：检测到的格式({detected_format})与元数据格式({original_format})不一致")
    
    # 转换为FLAC格式（这是转换器的核心功能）
    print(f"正在将{source_format}格式转换为FLAC格式...")
    flac_data = convert_to_flac(result, source_format)
    
    # 统一输出为FLAC格式
    file_name = base_name + '.flac'
    
    for char in illegal_chars:
        file_name = file_name.replace(char, '')
    print("歌曲名："+file_name)
    print(f"输出格式：FLAC（已从{source_format}转换）")
    mName = os.path.join(os.path.split(tarPath)[0], file_name)
    if os.path.exists(mName):
        f.close()
        return
    
    # 写入FLAC文件
    m = open(mName, 'wb')
    m.write(flac_data)
    m.flush()  # 确保数据写入磁盘
    os.fsync(m.fileno())  # 强制同步
    m.close()  # 关闭文件，以便后续元数据处理
    print("FLAC音频数据写入完成")



    # 统一使用FLAC格式处理元数据（所有文件都已转换为FLAC）
    try:
        audio = FLAC(mName)
        # 设置元数据
        audio["musicName"] = meta_data["musicName"]
        audio["artist"] = getArtist(meta_data["artist"])
        audio["album"] = meta_data["album"]
        
        if image_size > 0 and include_image:
            # 创建一个Image对象
            image = Image.open(io.BytesIO(image_data))

            # 创建一个Picture对象
            pic = Picture()
            pic.data = image_data
            pic.type = 3  # 3表示封面前面
            pic.mime = "image/jpeg"  # 或者 "image/png"
            pic.width, pic.height = image.size
            pic.depth = 24  # 颜色深度

            # 将图片添加到FLAC文件的元数据
            audio.add_picture(pic)
            print("已添加封面图片")
        elif image_size > 0 and not include_image:
            print("跳过封面图片处理（用户选择）")
        
        # 保存元数据到文件
        audio.save()
        print("FLAC元数据保存完成")
            
    except Exception as e:
        print(f"警告：无法写入FLAC元数据: {e}")
        print("文件已保存，但元数据可能不完整")

    m.close()
    f.close()
 
def getArtist(artist):
    artistName = ""
    for i in range(0, len(artist)):
        artistName += artist[i][0]
        if i != len(artist)-1:
            artistName += ", "
    return artistName

def detect_audio_format(data):
    """
    检测音频文件的实际格式（通过文件头）
    """
    if len(data) < 12:
        return "unknown"
    
    # 检测FLAC格式 (fLaC) - 无损格式
    if data[:4] == b'fLaC':
        return "flac"
    
    # 检测MP3格式 (ID3v2: "ID3" 或 MP3帧同步: 0xFF 0xFB/0xFA)
    if data[:3] == b'ID3':
        return "mp3"
    if len(data) >= 2 and data[0] == 0xFF and (data[1] & 0xE0) == 0xE0:
        return "mp3"
    
    # 检测WAV格式 (RIFF...WAVE) - 无损格式
    if data[:4] == b'RIFF' and len(data) >= 12 and data[8:12] == b'WAVE':
        return "wav"
    
    # 检测OGG格式
    if data[:4] == b'OggS':
        return "ogg"
    
    # 检测M4A/AAC格式 (ftyp)
    if len(data) >= 8 and data[4:8] == b'ftyp':
        return "m4a"
    
    return "unknown"

def check_ffmpeg_available():
    """检查ffmpeg是否可用"""
    try:
        subprocess.run(['ffmpeg', '-version'], 
                       stdout=subprocess.PIPE, 
                       stderr=subprocess.PIPE, 
                       check=True)
        return True
    except (FileNotFoundError, subprocess.CalledProcessError):
        return False

def convert_to_flac(input_data, original_format):
    """
    将音频数据转换为FLAC格式，保证最高音质
    :param input_data: 原始音频数据（bytes）
    :param original_format: 原始格式
    :return: FLAC格式的音频数据（bytes）
    """
    # 如果原始就是FLAC，直接返回（无损，完美）
    if original_format.lower() == "flac":
        print("原始格式为FLAC，无需转码，直接使用（100%无损）")
        return input_data
    
    # 检查ffmpeg是否可用
    if not check_ffmpeg_available():
        print("警告：未找到ffmpeg，无法进行格式转换")
        print("请安装ffmpeg: https://ffmpeg.org/download.html")
        print("或者使用原始格式输出")
        # 如果原始是WAV，可以尝试直接转换（但需要ffmpeg）
        return input_data
    
    # 如果原始是WAV，转换为FLAC（WAV是无损的，转换后也是无损）
    if original_format.lower() == "wav":
        print("原始格式为WAV，转换为FLAC（无损转换，音质100%保持）")
    
    # 其他格式需要转码，使用ffmpeg进行高质量转码
    print(f"检测到原始格式为{original_format}，使用ffmpeg转换为FLAC（最高质量设置）")
    
    try:
        # 创建临时文件
        with tempfile.NamedTemporaryFile(delete=False, suffix=f'.{original_format}') as temp_input:
            temp_input.write(input_data)
            temp_input_path = temp_input.name
        
        with tempfile.NamedTemporaryFile(delete=False, suffix='.flac') as temp_output:
            temp_output_path = temp_output.name
        
        # 使用ffmpeg进行转码，最高质量设置
        # -i: 输入文件
        # -compression_level 8: FLAC最高压缩级别（0-8，8最高，压缩率最高但速度慢）
        # -sample_fmt s24: 24位采样（比16位更高质量，如果原始支持）
        # -ar: 自动保持原始采样率
        # -ac: 自动保持原始声道数
        # -y: 覆盖输出文件
        # -loglevel error: 只显示错误信息
        cmd = [
            'ffmpeg',
            '-i', temp_input_path,
            '-compression_level', '8',  # FLAC最高压缩级别
            '-sample_fmt', 's24',      # 24位采样（更高质量，如果原始支持则使用）
            '-y',                     # 覆盖输出
            '-loglevel', 'error',     # 只显示错误
            temp_output_path
        ]
        
        # 执行转码，隐藏输出
        result = subprocess.run(
            cmd,
            stdout=subprocess.PIPE,
            stderr=subprocess.PIPE,
            check=True
        )
        
        # 读取转换后的FLAC数据
        with open(temp_output_path, 'rb') as f:
            flac_data = f.read()
        
        # 清理临时文件
        os.unlink(temp_input_path)
        os.unlink(temp_output_path)
        
        print("转码完成，已转换为FLAC格式")
        return flac_data
        
    except subprocess.CalledProcessError as e:
        print(f"警告：ffmpeg转码失败: {e.stderr.decode('utf-8', errors='ignore')}")
        print("尝试直接使用原始数据...")
        # 清理临时文件
        try:
            if 'temp_input_path' in locals():
                os.unlink(temp_input_path)
            if 'temp_output_path' in locals():
                os.unlink(temp_output_path)
        except:
            pass
        # 如果转码失败，返回原始数据（虽然格式不对，但至少不会丢失）
        return input_data
    except FileNotFoundError:
        print("错误：未找到ffmpeg，无法进行格式转换")
        print("请安装ffmpeg: https://ffmpeg.org/download.html")
        print("或者使用原始格式输出")
        return input_data
    except Exception as e:
        print(f"转码过程中出错: {e}")
        # 清理临时文件
        try:
            if 'temp_input_path' in locals():
                os.unlink(temp_input_path)
            if 'temp_output_path' in locals():
                os.unlink(temp_output_path)
        except:
            pass
        return input_data

if __name__ == '__main__':
    # 支持命令行参数
    if len(sys.argv) >= 3:
        oriPath = sys.argv[1]
        tarPath = sys.argv[2]
    elif len(sys.argv) == 2:
        oriPath = sys.argv[1]
        tarPath = input("输入目标文档路径后按回车:")
    else:
        oriPath = input("输入源文件文档路径之后按回车:")
        tarPath = input("输入目标文档路径后按回车:")
    
    # 检查源路径是否存在
    if not os.path.exists(oriPath):
        print(f"错误：源路径不存在: {oriPath}")
        input("按回车键退出...")
        sys.exit(1)
    
    if not os.path.isdir(oriPath):
        print(f"错误：源路径不是文件夹: {oriPath}")
        input("按回车键退出...")
        sys.exit(1)
    
    # 创建目标文件夹（如果不存在）
    if not os.path.exists(tarPath):
        try:
            os.makedirs(tarPath)
            print(f"已创建目标文件夹: {tarPath}")
        except Exception as e:
            print(f"错误：无法创建目标文件夹 {tarPath}: {e}")
            input("按回车键退出...")
            sys.exit(1)
    
    # 确保目标路径以路径分隔符结尾
    if tarPath[-1] != '/' and tarPath[-1] != '\\':
        tarPath += os.sep
    
    # 检查ffmpeg是否可用（用于格式转换）
    ffmpeg_available = check_ffmpeg_available()
    if not ffmpeg_available:
        print("=" * 60)
        print("警告：未检测到ffmpeg")
        print("ffmpeg是进行格式转换（MP3→FLAC等）的必需工具")
        print("如果原始格式不是FLAC，将无法进行转换")
        print("")
        print("安装ffmpeg:")
        print("  Windows: https://ffmpeg.org/download.html")
        print("  Linux: sudo apt install ffmpeg 或 sudo yum install ffmpeg")
        print("  Mac: brew install ffmpeg")
        print("=" * 60)
        print("")
    else:
        print("✓ ffmpeg已就绪，可以进行格式转换")
    
    # 询问是否转换图片
    while True:
        include_image_input = input("是否转换封面图片？(y/N，默认N): ").strip().lower()
        if include_image_input == '' or include_image_input == 'n' or include_image_input == 'no':
            include_image = False
            print("将跳过封面图片转换")
            break
        elif include_image_input == 'y' or include_image_input == 'yes':
            include_image = True
            print("将转换封面图片")
            break
        else:
            print("请输入 Y 或 N")
    
    try:
        list = os.listdir(oriPath)
        num = len(list)
        if num == 0:
            print("源文件夹为空，没有找到文件")
            input("按回车键退出...")
            sys.exit(0)
        
        print("共有"+str(num)+"个文件")
        print("正在转换...")
        for i in range(0, len(list)):
            print("正在转换第"+str(i+1)+"/"+str(num)+"个")
            path = os.path.join(oriPath, list[i])
            if os.path.isfile(path):
                startTime = time.time()
                try:
                    dump(path, tarPath, include_image)
                    endTime = time.time()
                    duration = endTime - startTime
                    print("第"+str(i+1)+"/"+str(num)+"个文件转换完成，用时"+str(round(duration, 2))+"秒")
                except Exception as e:
                    print(f"转换失败: {list[i]}, 错误: {e}")
        print("转换完成!")
        input("按回车键退出...")
    except Exception as e:
        print(f"错误：{e}")
        input("按回车键退出...")
        sys.exit(1)
