import os
import json
import time
import threading
from typing import List, Dict

from utils.config import Config

from utils.common.exception import GlobalException
from utils.common.enums import StatusCode
from utils.common.model.task_info import DownloadTaskInfo
from utils.common.model.callback import DownloaderCallback
from utils.common.request import RequestUtils
from utils.common.thread import Thread
from utils.common.formatter.formatter import FormatUtils
from utils.common.formatter.file_name_v2 import FileNameFormatter
from utils.common.const import Const

from utils.module.web.cdn import CDN

class DownloadRangeError(Exception):
    """分片下载异常：服务器未按 Range 返回数据，或分片数据不完整"""

class Utils:
    def __init__(self, parent, task_info: DownloadTaskInfo):
        self.parent: Downloader = parent
        self.task_info = task_info

        self.cache: Dict[str, dict] = {}
        self.speed_check_size: int = 0

    def get_total_file_size(self):
        total_size = 0

        for entry in self.parent.downloader_info_list:
            url_list, file_name = entry.get("url_list"), entry.get("file_name")

            if file_name in self.cache:
                # 已探测过的文件大小直接复用，避免重复请求 HEAD 接口
                total_size += self.cache.get(file_name).get("file_size")

                continue

            info = CDN.get_file_size(url_list)

            if not info:
                raise GlobalException(code = StatusCode.DownloadError, message = "无法获取下载链接，请在设置中关闭 CDN 替换功能后重试。")
            else:
                (url, file_size) = info

            total_size += file_size

            self.cache[file_name] = {
                "url": url,
                "file_size": file_size
            }

        if not self.task_info.total_file_size:
            self.task_info.total_file_size = total_size
    
    def get_file_range_list(self, file_name: str, file_path: str):
        entry = self.cache.get(file_name)

        self.parent.current_file_size = entry.get("file_size")

        self.create_local_file(file_path, self.parent.current_file_size)

        if not self.task_info.thread_info:
            self.task_info.thread_info = self.calc_file_ranges(self.parent.current_file_size)

    def calc_file_ranges(self, file_size: int):
        piece_size = self.get_piece_size(file_size)
        ranges = []

        for start in range(0, file_size, piece_size):
            end = min(start + piece_size - 1, file_size - 1)

            ranges.append([start, end])

        return ranges
    
    def get_piece_size(self, file_size: int):
        if file_size <= Const.Size_100MB:
            return 20 * Const.Size_1MB
        
        elif file_size <= Const.Size_1GB:
            return 35 * Const.Size_1MB
        
        else:
            return 50 * Const.Size_1MB
    
    def create_local_file(self, file_path: str, file_size: int):
        if not os.path.exists(file_path):
            with open(file_path, "wb") as f:
                f.seek(file_size - 1)
                f.write(b"\0")

    def retry_download(self, e, range_info: list) -> bool:
        # 重试次数按分片单独统计，避免并发下载时不同分片的失败次数相互累加
        retry_times = self.parent.range_retry_times.get(id(range_info), 0) + 1

        self.parent.range_retry_times[id(range_info)] = retry_times
        self.parent.retry_times += 1

        if retry_times > Config.Advanced.download_error_retry_count:
            self.parent.stop_event.set()

            raise GlobalException(code = StatusCode.MaxRetry.value, callback = self.onDownloadError) from e
        
        elif not Config.Advanced.retry_when_download_error:
            self.parent.stop_event.set()

            raise GlobalException(code = StatusCode.DownloadError.value, callback = self.onDownloadError) from e

        # 返回 True 交由调用方继续处理当前分片，从已下载位置断点续传
        return True

    def reset_flag(self):
        self.parent.stop_event.clear()

        self.parent.retry_times = 0
        self.parent.suspend_interval = 0
        self.speed_check_size = 0

    def update_download_progress(self, progress: int = None, speed: str = None):
        if self.parent.stop_event.is_set():
            return
        
        if progress:
            self.task_info.progress = int(progress)

        # 各分片的断点位置由下载线程实时更新，直接持久化即代表最新进度
        self.task_info.update()

        if speed:
            self.parent.callback.onDownloading(speed)

    def update_thread_info(self, range_info: list, chunk_size: int):
        self.task_info.current_downloaded_size += chunk_size
        self.task_info.total_downloaded_size += chunk_size

        range_info[0] += chunk_size

    def check_speed_limit(self, start_time: float, chunk_size: int = 0):
        if not Config.Download.enable_speed_limit:
            return

        self.speed_check_size += chunk_size

        if self.speed_check_size < Const.Size_1MB:
            # 每累计写入 1MB 才计算一次，避免每个分块都调用 time.time() 影响下载速度
            return

        self.speed_check_size = 0

        elapsed_time = time.time() - start_time
        expected_time = self.task_info.current_downloaded_size / self.speed_bps

        if elapsed_time < expected_time:
            time.sleep(expected_time - elapsed_time)

    def check_speed_suspend(self, speed: int):
        if Config.Advanced.retry_when_download_suspend:
            if speed == 0:
                self.parent.suspend_interval += 1
            else:
                self.parent.suspend_interval = 0

        if self.parent.suspend_interval > Config.Advanced.download_suspend_retry_interval and not self.parent.stop_event.is_set():
            self.parent.stop_download()

            Thread(target = self.restart_download).start()

    def update_start_time(self):
        if Config.Download.enable_speed_limit:
            if self.task_info.current_downloaded_size:
                return time.time() - self.task_info.current_downloaded_size / self.speed_bps
            else:
                return time.time()

    def restart_download(self):
        time.sleep(1)

        self.parent.start_download()

    def onDownloadError(self):
        self.parent.stop_download()

        self.parent.callback.onError()

    @property
    def speed_bps(self):
        return Config.Download.speed_mbps * 1024 * 1024
    
class Downloader:
    def __init__(self, task_info: DownloadTaskInfo, callback: DownloaderCallback):
        self.task_info = task_info
        self.callback = callback

        self.init_utils()

    def init_utils(self):
        self.utils = Utils(self, self.task_info)

        self.lock = threading.RLock()
        self.stop_event = threading.Event()

        self.downloader_info_list: List[dict] = []
        self.cdn_host_list = CDN.get_cdn_host_list()

        self.retry_times: int = 0
        self.suspend_interval: int = 0
        self.current_file_size: int = 0
        self.download_type: str = ""

        self.claimed_ranges: List[list] = []
        self.range_retry_times: Dict[int, int] = {}
        self.session_id: int = 0

        self.url: str = ""
        self.file_path: str = ""

        self.download_path = FileNameFormatter.get_download_path(self.task_info)

    def set_downloader_info(self, downloader_info: List[dict]):
        self.downloader_info_list = downloader_info

    def start_download(self):
        downloader_info = self.downloader_info_list[:1][0]

        self.download_type = downloader_info.get("type")

        file_name = downloader_info.get("file_name")
        self.file_path = os.path.join(self.download_path, file_name)
        self.utils.reset_flag()

        # 开启新的一轮下载，上一轮遗留的线程检测到会话变化后会自行退出
        self.session_id += 1

        with self.lock:
            self.claimed_ranges.clear()
            self.range_retry_times.clear()

        try:
            self.utils.get_total_file_size()

            self.url = self.utils.cache.get(file_name).get("url")
            self.utils.get_file_range_list(file_name, self.file_path)

            self.callback.onStart()

            Thread(target = self.listener, args = (self.session_id,)).start()

            self.start_next_thread()

        except Exception as e:
            raise GlobalException(code = StatusCode.DownloadError.value, callback = self.utils.onDownloadError) from e

    def start_next_thread(self):
        # 按配置的并发数启动下载线程，各线程自动领取下一个未下载的分片
        session_id, url, file_path = self.session_id, self.url, self.file_path

        thread_count = max(1, min(Config.Download.max_thread_count, len(self.task_info.thread_info)))

        threads = [Thread(target = self.range_download_worker, args = (session_id, url, file_path)) for _ in range(thread_count)]

        for thread in threads:
            thread.start()

        # 等待本轮分片全部结束，保证文件下载完成前不会切换到下一个文件
        for thread in threads:
            thread.join()

    def claim_range(self):
        with self.lock:
            for range_info in self.task_info.thread_info:
                if range_info[0] > range_info[1]:
                    # 已完成的分片，等待释放时清理
                    continue

                if not any(range_info is claimed for claimed in self.claimed_ranges):
                    self.claimed_ranges.append(range_info)

                    return range_info

        return None

    def release_range(self, range_info: list):
        with self.lock:
            self.claimed_ranges = [claimed for claimed in self.claimed_ranges if claimed is not range_info]

            self.range_retry_times.pop(id(range_info), None)

            if range_info[0] > range_info[1] and range_info in self.task_info.thread_info:
                # 分片下载完成，从列表中移除；列表始终按起始位置升序，保证断点续传的分片连续
                self.task_info.thread_info.remove(range_info)

    def range_download_worker(self, session_id: int, url: str, file_path: str):
        while not self.stop_event.is_set() and self.session_id == session_id:
            range_info = self.claim_range()

            if not range_info:
                break

            try:
                while not self.stop_event.is_set() and self.session_id == session_id:
                    if self.download_range(range_info, url, file_path):
                        break

            finally:
                self.release_range(range_info)

    def download_range(self, range_info: list, url: str, file_path: str) -> bool:
        """下载单个分片。返回 True 表示本分片处理结束（下载完成或已停止），返回 False 表示需要重试"""
        expected_size = range_info[1] - range_info[0] + 1

        try:
            with open(file_path, "r+b") as f:
                f.seek(range_info[0])

                start_time = self.utils.update_start_time()

                with RequestUtils.request_get(url, headers = RequestUtils.get_headers(referer_url = self.task_info.referer_url, sessdata = Config.User.SESSDATA, range = range_info), stream = True) as req:
                    if range_info[0] > 0 and req.status_code == 200:
                        # 服务器忽略了 Range 请求，继续写入会破坏已下载内容
                        raise DownloadRangeError("服务器未按分片返回数据")

                    received_size = 0

                    for chunk in req.iter_content(chunk_size = Const.Download_Chunk_Size):
                        if not chunk:
                            continue

                        if self.stop_event.is_set():
                            return True

                        f.write(chunk)

                        received_size += len(chunk)

                        self.utils.update_thread_info(range_info, len(chunk))

                        self.utils.check_speed_limit(start_time, len(chunk))

                        if received_size >= expected_size:
                            break

                    if received_size < expected_size:
                        if self.stop_event.is_set():
                            return True

                        # 分片未下载完整，交给重试逻辑从断点继续下载
                        raise DownloadRangeError(f"分片数据不完整：{received_size}/{expected_size}")

        except Exception as e:
            if self.stop_event.is_set():
                return True

            self.utils.retry_download(e, range_info)

            return False

        return True

    def stop_download(self):
        self.stop_event.set()

        self.utils.cache.clear()

    def listener(self, session_id: int):
        # 绑定会话编号，避免上一轮下载任务的监听线程影响当前任务
        while not self.stop_event.is_set() and self.session_id == session_id and self.task_info.current_downloaded_size < self.current_file_size:
            temp_downloaded_size = self.task_info.current_downloaded_size

            time.sleep(1)

            with self.lock:
                speed = self.task_info.current_downloaded_size - temp_downloaded_size
                total_progress = (self.task_info.total_downloaded_size / self.task_info.total_file_size) * 100

                self.utils.update_download_progress(total_progress, FormatUtils.format_speed(speed))

                self.utils.check_speed_suspend(speed)

        if not self.stop_event.is_set() and self.session_id == session_id:
            self.download_complete()

    def download_complete(self):
        with self.lock:
            self.claimed_ranges.clear()
            self.range_retry_times.clear()
            self.task_info.thread_info.clear()

        if self.downloader_info_list:
            # 文件已下载完成，释放其缓存的文件信息
            self.utils.cache.pop(self.downloader_info_list[0].get("file_name"), None)

        self.task_info.download_items.remove(self.download_type)
        self.task_info.current_downloaded_size = 0

        del self.downloader_info_list[:1]

        self.utils.update_download_progress()

        if self.downloader_info_list:
            Thread(self.start_download).start()
        else:
            self.callback.onComplete()
