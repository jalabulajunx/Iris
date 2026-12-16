import md5 from '../../src/js/util/md5';

describe('md5', () => {
  it('matches known digests', () => {
    expect(md5('')).toBe('d41d8cd98f00b204e9800998ecf8427e');
    expect(md5('abc')).toBe('900150983cd24fb0d6963f7d28e17f72');
    expect(md5('The quick brown fox jumps over the lazy dog')).toBe('9e107d9d372bb6826bd81d3542a419d6');
  });
  it('matches the Subsonic API documentation example', () => {
    // password "sesame", salt "c19b2d"
    expect(md5('sesamec19b2d')).toBe('26719a1196d2a940705a59634eb18eab');
  });
  it('hashes UTF-8 and block boundaries', () => {
    expect(md5('pässwörd✓x')).toBe('81dafef8945419857e2599199a7ec574');
    expect(md5('a'.repeat(64))).toBe('014842d480b571495a4a0363793f7367');
    expect(md5('a'.repeat(119))).toBe('8a7bd0732ed6a28ce75f6dabc90e1613');
  });
});
