class Const:
    Size_1TB = 1024 * 1024 * 1024 * 1024
    Size_1GB = 1024 * 1024 * 1024
    Size_100MB = 100 * 1024 * 1024
    Size_1MB = 1024 * 1024
    Size_1KB = 1024

    # 单次读取的下载分块大小（原实现为 2KB，循环与加锁开销过大）
    Download_Chunk_Size = 256 * 1024