/// The bundled album is separate from Android's media store.
class GalleryPhoto {
  const GalleryPhoto(
    this.asset,
    this.title,
    this.caption, {
    this.aspectRatio = .8,
  });
  final String asset, title, caption;
  final double aspectRatio;
}

const galleryPhotos = <GalleryPhoto>[
  GalleryPhoto('assets/gallery/aurora.webp', '极光之夜', '雪山上空，绿光漫过夜色。'),
  GalleryPhoto('assets/gallery/japan.webp', '京都暮色', '五重塔下，街巷的灯刚刚亮起。'),
  GalleryPhoto('assets/gallery/cabin.webp', '山湖木舟', '小舟系在木屋旁，远处是群山。'),
  GalleryPhoto('assets/gallery/tropic.webp', '潮汐', '晴空下的一道海浪。'),
  GalleryPhoto('assets/gallery/forest.webp', '林间小路', '阳光穿过枝叶，落在林间。'),
  GalleryPhoto('assets/gallery/sands.webp', '远山', '暮色把山脊染成深浅不同的蓝。'),
  GalleryPhoto('assets/gallery/cliff.webp', '穿过峡谷', '一条公路向赤色岩壁深处延伸。'),
  GalleryPhoto('assets/gallery/dune.webp', '红色荒漠', '平地尽头，砂岩迎着日光。'),
  GalleryPhoto('assets/gallery/city.webp', '霓虹街角', '深夜街道映着紫色灯光。'),
  GalleryPhoto(
    'assets/earthrise.jpg',
    '地出',
    '阿波罗 8 号 · 1968 年 12 月',
    aspectRatio: 1,
  ),
];
