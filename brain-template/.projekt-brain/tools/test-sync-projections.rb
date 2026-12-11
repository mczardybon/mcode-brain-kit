require "fileutils"
require "minitest/autorun"
require "open3"
require "rbconfig"
require "tmpdir"
require "yaml"

class ProjectionLinksTest < Minitest::Test
  def setup
    @root = Dir.mktmpdir("second-brain-projections-")
    FileUtils.mkdir_p(File.join(@root, "tools"))
    FileUtils.cp(File.join(__dir__, "sync-projections.rb"), File.join(@root, "tools/sync-projections.rb"))
    @a = { "id" => "knowledge/a", "title" => "Topic A", "sources" => ["source/web"],
           "related" => ["knowledge/b"], "claims" => [{ "evidence" => ["source/web"] }] }
    @b = { "id" => "knowledge/b", "title" => "Topic B", "sources" => [],
           "related" => [], "claims" => [{ "evidence" => ["source/clip"] }] }
    @source = { "id" => "source/web", "title" => "Reference", "uri" => "https://example.org/ocr" }
    @clip = { "id" => "source/clip", "title" => "Clipping", "uri" => "https://example.org/ocr",
              "capture" => { "snapshot_path" => "sources/raw/OCR clipping.md" } }
    write_yaml("knowledge/a.yaml", @a)
    write_yaml("knowledge/b.yaml", @b)
    write_yaml("sources/records/web.yaml", @source)
    write_yaml("sources/records/clip.yaml", @clip)
    write_yaml("index.yaml", {
      "knowledge" => [entry(@a, "knowledge/a.yaml"), entry(@b, "knowledge/b.yaml")],
      "sources" => [entry(@source, "sources/records/web.yaml"), entry(@clip, "sources/records/clip.yaml")]
    })
    write_yaml("usage.yaml", { "title" => "Usage" })
    write_yaml("log.yaml", { "events" => [{ "inputs" => ["source/web"] }] })
    write_yaml(".write-lock/owner.yaml", { "actor" => "test" })
    FileUtils.mkdir_p(File.join(@root, "sources/raw"))
    File.write(File.join(@root, "sources/raw/OCR clipping.md"), "# Immutable clipping\n")
  end

  def teardown
    FileUtils.remove_entry(@root)
  end

  def entry(data, path)
    { "id" => data.fetch("id"), "title" => data.fetch("title"), "path" => path }
  end

  def write_yaml(path, data)
    target = File.join(@root, path)
    FileUtils.mkdir_p(File.dirname(target))
    File.write(target, data.to_yaml)
  end

  def generate
    Open3.capture3(RbConfig.ruby, File.join(@root, "tools/sync-projections.rb"))
  end

  def projection(path)
    File.read(File.join(@root, "projections", path))
  end

  def test_typed_links_backlinks_capture_links_and_coverage
    _, error, status = generate
    assert status.success?, error
    a = projection("knowledge/a.md")
    assert_includes a, "## Related topics\n\n- [[projections/knowledge/b|Topic B]]"
    assert_includes a, "## Evidence\n\n- [[projections/sources/records/web|Reference]]"
    assert_equal 1, a.scan("[[projections/sources/records/web|").length
    refute_includes a, "[[projections/knowledge/a|"
    assert_includes projection("knowledge/b.md"), "[[projections/knowledge/a|Topic A]]"
    web = projection("sources/records/web.md")
    assert_includes web, "## Referenced by\n\n- [[projections/knowledge/a|Topic A]]"
    refute_includes web, "projections/log"
    assert_includes web, "## Other captures of this source"
    assert_includes web, "[[projections/sources/records/clip|Clipping]]"
    clip = projection("sources/records/clip.md")
    assert_includes clip, "## Referenced by\n\n- [[projections/knowledge/b|Topic B]]"
    assert_includes clip, "[[sources/raw/OCR clipping|Open captured source]]"
    assert_includes clip, "[Open original source](<https://example.org/ocr>)"
    assert_includes projection("README.md"), "[[projections/index|"
    assert_includes projection("index.md"), "## Sources"
    assert_equal "# Immutable clipping\n", File.read(File.join(@root, "sources/raw/OCR clipping.md"))
    refute File.exist?(File.join(@root, "projections/.write-lock/owner.md"))
    Dir[File.join(@root, "**/*.yaml")].reject { |path| path.include?("/.write-lock/") }.each do |path|
      relative = path.delete_prefix("#{@root}/").sub(/\.yaml\z/, ".md")
      assert_includes projection(relative), "Human-only generated projection"
    end
    Dir[File.join(@root, "projections/**/*.md")].each do |path|
      File.read(path).scan(/\[\[([^|\]]+)(?:\|[^\]]*)?\]\]/).flatten.each do |target|
        assert File.file?(File.join(@root, "#{target}.md")), "Unresolved link: #{target}"
      end
    end
  end

  def test_dangling_related_link_fails_before_replacing_projections
    assert generate.last.success?
    previous = projection("knowledge/a.md")
    @a["related"] << "knowledge/missing"
    write_yaml("knowledge/a.yaml", @a)
    _, error, status = generate
    refute status.success?
    assert_includes error, "Unresolved record link"
    assert_equal previous, projection("knowledge/a.md")
  end

  def test_missing_snapshot_fails_before_replacing_projections
    assert generate.last.success?
    previous = projection("sources/records/clip.md")
    @clip["capture"]["snapshot_path"] = "sources/raw/missing.md"
    write_yaml("sources/records/clip.yaml", @clip)
    _, error, status = generate
    refute status.success?
    assert_includes error, "Missing or invalid snapshot"
    assert_equal previous, projection("sources/records/clip.md")
  end
end
